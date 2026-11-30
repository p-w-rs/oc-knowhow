# env: tn
# expect-contains: OK
# Shows: Neptune's break-and-repair reduction fusion (PLDI 2026) in NumPy. A consumer reduction X = X f g(r, c)
# that reads a producer reduction r can be fused anyway if a repair h(t, r, r') exists with Eq. 3
# h(g(r, c), r, r') = g(r', c) and Eq. 4 h(x f y, r, r') = h(x, r, r') f h(y, r, r'); if g is invertible in c,
# Eq. 5 builds it: h(t, r, r') = g(r', g_c^-1(r, t)). Here h is derived numerically (root finding instead of
# SymPy) for softmax/attention, the overflow-safe L2 norm and RMSNorm + row max, and both conditions are checked;
# the rolling update (FlashAttention) and the split-K update (FlashDecoding) are checked against two-pass
# attention; the unnormalized "sum of exp, divide at the end" form overflows in float32 while the repaired one
# does not; and the Welford case shows Eq. 5 failing until the state is extended with the count.
import time

import numpy as np
from scipy.optimize import brentq

t_start = time.perf_counter()
rng = np.random.default_rng(0)


def derive_h(g, c_lo, c_hi):
    """Eq. 5: solve g(r, c) = t for c (g monotone in c on [c_lo, c_hi]), then return g(r', c)."""
    def h(t, r, r2):
        c = brentq(lambda c: g(r, c) - t, c_lo, c_hi, xtol=1e-13, rtol=1e-13, maxiter=500)
        return g(r2, c)
    return h


EPS = 1e-6
cases = {
    # name: reducer f, term g(r, c), closed-form h, bracket for c, samplers for r, c and for t values
    "softmax/attention": (np.add, lambda r, c: np.exp(c - r), lambda t, r, r2: t * np.exp(r - r2), (-60, 60),
                          lambda n: rng.uniform(-3, 3, n), lambda n: rng.uniform(-5, 5, n),
                          lambda n: rng.uniform(1e-3, 50, n)),
    "L2 norm (x/max)^2": (np.add, lambda r, c: (c / r) ** 2, lambda t, r, r2: t * r**2 / r2**2, (0, 1e4),
                          lambda n: rng.uniform(0.5, 3, n), lambda n: rng.uniform(-5, 5, n),
                          lambda n: rng.uniform(0, 50, n)),
    "RMSNorm + row max": (np.maximum, lambda r, c: c / np.sqrt(r + EPS),
                          lambda t, r, r2: np.sqrt(r + EPS) / np.sqrt(r2 + EPS) * t, (-1e4, 1e4),
                          lambda n: rng.uniform(0.1, 4, n), lambda n: rng.uniform(-5, 5, n),
                          lambda n: rng.uniform(-50, 50, n)),
}
N = 200
for name, (f, g, h_closed, (lo, hi), r_s, c_s, t_s) in cases.items():
    h = derive_h(g, lo, hi)
    r, r2, c = r_s(N), r_s(N), c_s(N)
    eq3 = max(abs(h(g(a, b), a, a2) - g(a2, b)) / (1 + abs(g(a2, b))) for a, a2, b in zip(r, r2, c))
    x, y = t_s(N), t_s(N)
    eq4 = max(abs(h(f(p, q), a, a2) - f(h(p, a, a2), h(q, a, a2))) / (1 + abs(f(p, q)))
              for p, q, a, a2 in zip(x, y, r, r2))
    vs_closed = max(abs(h(p, a, a2) - h_closed(p, a, a2)) / (1 + abs(p)) for p, a, a2 in zip(x, r, r2))
    print(f"{name:18s} Eq.3 err {eq3:.1e}  Eq.4 err {eq4:.1e}  derived vs closed form {vs_closed:.1e}")
    assert eq3 < 1e-9 and eq4 < 1e-9 and vs_closed < 1e-9

# the exponent's sign matters: t*exp(r' - r) violates Eq. 3 whenever r != r'
g_att = cases["softmax/attention"][1]
bad = max(abs(t * np.exp(b - a) - g_att(b, cc)) for a, b, cc in zip(rng.uniform(-3, 3, 50), rng.uniform(-3, 3, 50),
                                                              rng.uniform(-5, 5, 50)) for t in [g_att(a, cc)])
print(f"wrong sign t*exp(r'-r): Eq.3 error {bad:.2f}")
assert bad > 0.1

# ---- online softmax over one row: rolling update with block size B (running max m, repaired sum s) ----
x = rng.normal(0, 3, 4096)
m, s = -np.inf, 0.0
for blk in x.reshape(-1, 128):
    m_new = max(m, blk.max())
    s = s * np.exp(m - m_new) + np.exp(blk - m_new).sum()      # h(t, m, m') = t * exp(m - m')
    m = m_new
two_pass = np.exp(x - x.max()).sum()
print(f"online softmax denominator rel err vs two-pass: {abs(s - two_pass) / two_pass:.1e}")
assert abs(s - two_pass) / two_pass < 1e-12


def attention_ref(Q, K, V):
    S = Q @ K.T / np.sqrt(Q.shape[1])
    P = np.exp(S - S.max(axis=1, keepdims=True))
    return (P / P.sum(axis=1, keepdims=True)) @ V


def attention_rolling(Q, K, V, block, dtype=np.float64):
    """Rolling update (FlashAttention-style): one pass over key blocks; repairs l and acc with exp(m - m')."""
    Q, K, V = (a.astype(dtype) for a in (Q, K, V))
    scale = dtype(1 / np.sqrt(Q.shape[1]))
    m = np.full((Q.shape[0], 1), -np.inf, dtype)
    l = np.zeros((Q.shape[0], 1), dtype)
    acc = np.zeros((Q.shape[0], V.shape[1]), dtype)
    for j in range(0, K.shape[0], block):
        S = (Q @ K[j:j + block].T) * scale
        m_new = np.maximum(m, S.max(axis=1, keepdims=True))
        repair = np.exp(m - m_new)
        P = np.exp(S - m_new)
        l = l * repair + P.sum(axis=1, keepdims=True)
        acc = acc * repair + P @ V[j:j + block]
        m = m_new
    return acc / l, (m, l, acc)


def attention_split_k(Q, K, V, splits, block):
    """Split-K update (FlashDecoding-style): independent partials per key split, repaired in a global combine."""
    parts = [attention_rolling(Q, Kc, Vc, block)[1] for Kc, Vc in zip(np.array_split(K, splits),
                                                                       np.array_split(V, splits))]
    m_g = np.max([p[0] for p in parts], axis=0)
    l_g = sum(np.exp(m_l - m_g) * l_l for m_l, l_l, _ in parts)         # h applied on the right of f
    acc_g = sum(np.exp(m_l - m_g) * acc_l for m_l, _, acc_l in parts)
    return acc_g / l_g


Lq, Lk, d = 16, 1000, 64
Q, K, V = rng.normal(size=(Lq, d)), rng.normal(size=(Lk, d)), rng.normal(size=(Lk, d))
ref = attention_ref(Q, K, V)
e_roll = abs(attention_rolling(Q, K, V, 64)[0] - ref).max()
e_split = abs(attention_split_k(Q, K, V, 7, 64) - ref).max()
print(f"attention, rolling update (64-key blocks): max err {e_roll:.1e}; split-K (7 splits): max err {e_split:.1e}")
assert e_roll < 1e-12 and e_split < 1e-12

# ---- float32: the unnormalized form (exp(QK^T) summed, divided at the end) overflows; the repaired one does not ----
Qb = (Q * 25).astype(np.float32)                    # large logits: max S ~ 1e2 > log(float32 max) = 88.7
S32 = (Qb @ K.astype(np.float32).T) / np.float32(np.sqrt(d))
with np.errstate(over="ignore", invalid="ignore"):
    E = np.exp(S32)
    unnorm = (E @ V.astype(np.float32)) / E.sum(axis=1, keepdims=True)
ref_b = attention_ref(Qb.astype(np.float64), K, V)
rep32 = attention_rolling(Qb, K, V, 64, dtype=np.float32)[0]
err32 = abs(rep32 - ref_b).max() / abs(ref_b).max()
print(f"float32, max logit {S32.max():.1f}: unnormalized form has {np.isnan(unnorm).sum()} NaN of {unnorm.size};"
      f" repaired rel err {err32:.1e}")
assert np.isnan(unnorm).any() and np.isfinite(rep32).all() and err32 < 5e-5

# ---- one-pass overflow-safe L2 norm: running max r, t = sum (x/r)^2 repaired by t * r^2 / r'^2 ----
x32 = (rng.normal(size=10000) * 1e20).astype(np.float32)
with np.errstate(over="ignore"):
    naive = np.sqrt(np.sum(x32 * x32, dtype=np.float32))
r, t = np.float32(0), np.float32(0)
for blk in x32.reshape(-1, 500):
    r_new = max(r, np.abs(blk).max())
    t = t * (r / r_new) ** 2 + np.sum((blk / r_new) ** 2, dtype=np.float32)
    r = r_new
one_pass = r * np.sqrt(t)
exact = np.sqrt(np.sum(x32.astype(np.float64) ** 2))
print(f"L2 norm of 1e20-scale float32 data: naive {naive}, one-pass repaired rel err {abs(one_pass - exact) / exact:.1e}")
assert np.isinf(naive) and abs(one_pass - exact) / exact < 1e-5

# ---- RMSNorm + per-row max fused in one pass (f = max; h scales by sqrt(r+eps)/sqrt(r'+eps) > 0) ----
row = rng.normal(size=4096)
n = row.size
ms_run, mx = 0.0, -np.inf
for blk in row.reshape(-1, 256):
    ms_new = ms_run + (blk**2).sum() / n                         # running partial of mean(x^2)
    mx = max(mx * np.sqrt(ms_run + EPS) / np.sqrt(ms_new + EPS) if np.isfinite(mx) else mx,
             (blk / np.sqrt(ms_new + EPS)).max())
    ms_run = ms_new
ref_mx = (row / np.sqrt((row**2).mean() + EPS)).max()
print(f"RMSNorm row max, one pass vs two pass: abs err {abs(mx - ref_mx):.1e}")
assert abs(mx - ref_mx) < 1e-12

# ---- Welford: g(r, c) = (c - r)^2 with r = mean; Eq. 5 gives h = (sqrt(t) + r - r')^2, which violates Eq. 4 ----
h_w = lambda t, r, r2: (np.sqrt(t) + r - r2) ** 2
viol = max(abs(h_w(p + q, a, b) - (h_w(p, a, b) + h_w(q, a, b)))
           for p, q, a, b in zip(rng.uniform(0, 4, 50), rng.uniform(0, 4, 50), rng.uniform(-1, 1, 50),
                                 rng.uniform(-1, 1, 50)))
print(f"Welford: Eq. 5 repair breaks Eq. 4 by up to {viol:.2f}  (no repair from (t, r, r') alone)")
assert viol > 0.1
# with the count n in the state (and sum(c - r) = 0 for the exact running mean) the repair exists:
# sum (c - r')^2 = t + n (r - r')^2  -> exactly Welford's update
data = rng.normal(3, 2, 5000)
cnt, mean, m2 = 0, 0.0, 0.0
for c in data:
    mean_new = mean + (c - mean) / (cnt + 1)
    m2 = m2 + cnt * (mean - mean_new) ** 2 + (c - mean_new) ** 2      # repair old terms, add the new one
    cnt, mean = cnt + 1, mean_new
print(f"extended-state repair (Welford): var rel err {abs(m2 / cnt - data.var()) / data.var():.1e}")
assert abs(m2 / cnt - data.var()) / data.var() < 1e-12

print(f"time {time.perf_counter() - t_start:.2f} s")
print("OK")
