# env: tn
# expect-contains: OK
# Shows: two-site DMRG = alternating optimization of MPS cores, written only with contractions, SVD and a Krylov
# eigensolver. The Heisenberg Hamiltonian is a 5x5 MPO (an automaton that emits each term once; checked against the
# full matrix for N=8). Each step solves an ordinary eigenproblem for two merged cores (canonical form => no metric),
# matrix-free from cached left/right environments, then splits them by truncated SVD (adaptive bond dimension) and
# moves the orthogonality centre. N=12 against exact diagonalization: the error falls with chi and tracks the
# discarded weight; N=40 (dimension 2^40 ~ 1.1e12) runs in seconds. Work per step grows ~ chi^3.
import time

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import LinearOperator, eigsh

d = 2
Sp = np.array([[0.0, 1.0], [0.0, 0.0]])
Sm = Sp.T.copy()
Sz = np.diag([0.5, -0.5])
I2 = np.eye(2)


def heisenberg_mpo():
    """W[w_left, w_right, s_out, s_in]: state 4 = 'nothing placed yet', state 0 = 'term finished'."""
    W = np.zeros((5, 5, d, d))
    W[0, 0] = I2
    W[1, 0], W[2, 0], W[3, 0] = Sp, Sm, Sz                       # second half of a term, then done
    W[4, 1], W[4, 2], W[4, 3], W[4, 4] = 0.5 * Sm, 0.5 * Sp, Sz, I2  # first half of a term, or wait
    return W


def exact_hamiltonian(N):
    def op(o, i):
        return sp.kron(sp.kron(sp.identity(2 ** i), sp.csr_matrix(o)), sp.identity(2 ** (N - i - 1)))
    H = sp.csr_matrix((2 ** N, 2 ** N))
    for i in range(N - 1):
        H += 0.5 * (op(Sp, i) @ op(Sm, i + 1) + op(Sm, i) @ op(Sp, i + 1)) + op(Sz, i) @ op(Sz, i + 1)
    return H


def mpo_to_matrix(W, N):
    left = np.zeros(5)
    left[4] = 1.0
    right = np.zeros(5)
    right[0] = 1.0
    T = np.einsum("w,wvst->vst", left, W)                        # (bond, out, in)
    for _ in range(N - 1):
        T = np.einsum("vab,vucd->uacbd", T, W).reshape(5, T.shape[1] * d, T.shape[2] * d)
    return np.einsum("vst,v->st", T, right)


def dmrg(N, chi, sweeps, seed=0):
    rng = np.random.default_rng(seed)
    W = heisenberg_mpo()
    A = [rng.standard_normal((1 if k == 0 else 2, d, 1 if k == N - 1 else 2)) for k in range(N)]
    for k in range(N - 1, 0, -1):                                # right-canonicalize: the centre is site 0
        Dl, _, Dr = A[k].shape
        Q, R = np.linalg.qr(A[k].reshape(Dl, d * Dr).T)
        A[k] = Q.T.reshape(-1, d, Dr)
        A[k - 1] = np.einsum("asb,bc->asc", A[k - 1], R.T)
    L, Rn = [None] * N, [None] * N                               # environments (bra bond, MPO bond, ket bond)
    L[0] = np.zeros((1, 5, 1))
    L[0][0, 4, 0] = 1
    Rn[N - 1] = np.zeros((1, 5, 1))
    Rn[N - 1][0, 0, 0] = 1
    for k in range(N - 1, 0, -1):
        Rn[k - 1] = np.einsum("asb,wvts,ctd,dvb->cwa", A[k], W, A[k], Rn[k], optimize=True)
    energies, max_dropped = [], 0.0

    def solve(i):
        Dl, Dr = A[i].shape[0], A[i + 1].shape[2]
        Le, Re = L[i], Rn[i + 1]

        def matvec(x):                                           # H_eff x as four contractions, never a matrix
            t = x.reshape(Dl, d, d, Dr)
            y = np.einsum("pwa,astc->pwstc", Le, t, optimize=True)
            y = np.einsum("pwstc,wvqs->pvqtc", y, W, optimize=True)
            y = np.einsum("pvqtc,vurt->pqurc", y, W, optimize=True)
            y = np.einsum("pqurc,euc->pqre", y, Re, optimize=True)
            return y.reshape(-1)

        n = Dl * d * d * Dr
        v0 = np.einsum("asb,btc->astc", A[i], A[i + 1]).reshape(-1)   # warm start from the current state
        if n <= 4:
            w, V = np.linalg.eigh(np.column_stack([matvec(e) for e in np.eye(n)]))
        else:
            w, V = eigsh(LinearOperator((n, n), matvec=matvec, dtype=float), k=1, which="SA", v0=v0, tol=1e-12)
        return w[0], V[:, 0].reshape(Dl * d, d * Dr)

    def split(theta):
        nonlocal max_dropped
        U, s, Vt = np.linalg.svd(theta, full_matrices=False)
        keep = min(chi, int(np.sum(s > 1e-14)))
        max_dropped = max(max_dropped, float(np.sum(s[keep:] ** 2)))   # discarded weight (state has norm 1)
        return U[:, :keep], s[:keep], Vt[:keep], keep

    for _ in range(sweeps):
        for i in range(N - 1):                                   # left -> right: centre moves right
            E, theta = solve(i)
            U, s, Vt, keep = split(theta)
            A[i] = U.reshape(-1, d, keep)
            A[i + 1] = (s[:, None] * Vt).reshape(keep, d, -1)
            L[i + 1] = np.einsum("pwa,asb,wvts,ptq->qvb", L[i], A[i], W, A[i], optimize=True)
        for i in range(N - 2, -1, -1):                           # right -> left
            E, theta = solve(i)
            U, s, Vt, keep = split(theta)
            A[i] = (U * s).reshape(-1, d, keep)
            A[i + 1] = Vt.reshape(keep, d, -1)
            Rn[i] = np.einsum("asb,wvts,ctd,dvb->cwa", A[i + 1], W, A[i + 1], Rn[i + 1], optimize=True)
        energies.append(E)
    return energies, max_dropped, A


print("== MPO check: the 5x5 automaton MPO equals the Hamiltonian (N=8, 256x256) ==")
diff = np.abs(mpo_to_matrix(heisenberg_mpo(), 8) - exact_hamiltonian(8).toarray()).max()
print(f"max |MPO - H| = {diff:.1e}")
assert diff < 1e-14

N = 12
E0 = eigsh(exact_hamiltonian(N), k=1, which="SA")[0][0]
print(f"\n== N={N}: exact ground energy (Lanczos on the sparse 4096x4096 H) = {E0:.12f} ==")
errs, drops = [], []
for chi in [2, 4, 8, 16, 32]:
    t0 = time.time()
    Es, dropped, A = dmrg(N, chi, sweeps=4)
    errs.append(Es[-1] - E0)
    drops.append(dropped)
    print(f"chi={chi:>2}: E = {Es[-1]:.12f}  E-E0 = {errs[-1]:.2e}  max discarded weight {dropped:.1e}  "
          f"bonds {[G.shape[2] for G in A[:-1]]}  ({time.time() - t0:.2f} s)")
    if chi == 32:
        psi = A[0]
        for G in A[1:]:
            psi = np.tensordot(psi, G, axes=([-1], [0]))
        psi = psi.reshape(-1)
        Hpsi = exact_hamiltonian(N) @ psi
        print(f"         gauge-invariant check: <psi|psi> = {psi @ psi:.12f}, <psi|H|psi> = {psi @ Hpsi:.12f}")
        assert abs(psi @ psi - 1) < 1e-10 and abs(psi @ Hpsi - Es[-1]) < 1e-10
assert all(e >= -1e-10 for e in errs)                            # variational: never below the exact energy
assert all(b < a for a, b in zip(errs, errs[1:])) and errs[-1] < 1e-9
assert all(0.5 * w < e < 50 * w for e, w in zip(errs[:-1], drops[:-1]))   # the error tracks the discarded weight

N = 40
print(f"\n== N={N}: Hilbert space 2^40 = {2 ** 40:.2e} (exact diagonalization impossible) ==")
res = {}
for chi in [8, 16]:
    t0 = time.time()
    Es, dropped, _ = dmrg(N, chi, sweeps=3)
    res[chi] = (Es[-1], time.time() - t0)
    print(f"chi={chi:>2}: E = {Es[-1]:.10f}  E/(N-1) = {Es[-1] / (N - 1):.6f}  max discarded weight {dropped:.1e}  "
          f"({res[chi][1]:.1f} s)")
print(f"infinite chain: 1/4 - ln 2 = {0.25 - np.log(2):.6f} per bond (open ends make the finite chain lower)")
assert res[16][0] < res[8][0] and abs(res[16][0] - res[8][0]) < 1e-2 and res[16][1] > 2 * res[8][1]
print("OK")
