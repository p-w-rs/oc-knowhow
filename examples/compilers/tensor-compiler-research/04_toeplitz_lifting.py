# env: tn
# expect-contains: OK
# Shows: HARDBOILED's (CGO 2026) "linear operators in disguise": single-channel convolutions and resampling are
# matrix products once the kernel is laid out as a Toeplitz matrix A_K(y, x) = K(y - x), 0 <= y - x < l.
# Checked in NumPy against direct evaluation / scipy: 1-D convolution as (h overlapped rows) x (Toeplitz tile)
# with the paper's WMMA-like shape (32 x 16) @ (16 x 8) per 8-tap chunk; 2-D convolution with ry left as a serial
# loop; downsampling by 2 (A(y, x) = K(y - 2x)); upsampling by 2 as a multiphase filter whose phases are stored
# innermost; 16 x 16 DCT denoising as four matmuls per tile (vs scipy.fft.dctn). Plus a plain-Python model of the
# structural tensor-core rule tinygrad uses (REDUCE(ADD) over MUL where each operand has a range the other lacks):
# matmul and multi-channel convolution match, a single-channel convolution does not (K has no private range),
# the Toeplitz form does — the gap that lifting closes.
import time

import numpy as np
from scipy import fft, signal

t_start = time.perf_counter()
rng = np.random.default_rng(0)


def direct_conv1d(I, K):                      # O(x) = sum_{0 <= r < l} I(x + r) K(r)   ("valid" correlation)
    l = len(K)
    return np.array([I[x:x + l] @ K for x in range(len(I) - l + 1)])


def toeplitz(K, k, rows):
    """A[y, x] = K(y - x) for 0 <= y - x < len(K): rows = k + l - 1 inputs per k outputs."""
    A = np.zeros((rows, k))
    for x in range(k):
        for r, kv in enumerate(K):
            if x + r < rows:
                A[x + r, x] = kv
    return A


# ---- 1-D: 256-output segments = 32 rows x 8 outputs; taps in chunks of 8 -> (32 x 16) @ (16 x 8) per chunk ----
l, k, h = 32, 8, 32
I = rng.normal(size=4096 + l)
K = rng.normal(size=l)
ref = direct_conv1d(I, K)
out = np.zeros(len(ref))
for seg in range(0, 4096, h * k):
    acc = np.zeros((h, k))
    for c in range(0, l, 8):                                  # serial loop over tap chunks (the rx outer loop)
        T = toeplitz(K[c:c + 8], k, 16)                       # 16 x 8: rows = k + 8, one zero row of padding
        rows = np.stack([I[seg + j * k + c: seg + j * k + c + 16] for j in range(h)])   # 32 overlapped vectors
        acc += rows @ T                                       # one (32 x 16) @ (16 x 8) MMA
    out[seg:seg + h * k] = acc.reshape(-1)
err1 = abs(out[:4096] - ref[:4096]).max()
nz = np.count_nonzero(toeplitz(np.ones(8), k, 16))
print(f"1-D conv, l={l}: Toeplitz-tiled matmuls vs direct max err {err1:.1e}; each 16x8 tile is {nz}/128 nonzero"
      f" ({128 / nz:.0f}x the useful MACs)")
assert err1 < 1e-11
# im2col for one channel is a matrix-VECTOR product: (outputs x l) @ (l x 1) -> N = 1, no tensor-core shape
im2col = np.stack([I[x:x + l] for x in range(256)])
assert abs(im2col @ K - ref[:256]).max() < 1e-11 and (im2col @ K[:, None]).shape[1] == 1
print("im2col of a single-channel conv: (256 x 32) @ (32 x 1), a mat-vec; Toeplitz: N = k = 8 columns per tile")

# ---- 2-D: O(x, y) = sum_ry [1-D conv of row y + ry with K(:, ry)]: ry stays a serial outer loop ----
img = rng.normal(size=(64, 80))
K2 = rng.normal(size=(5, 7))                                  # K2[ry, rx]
ref2 = signal.correlate2d(img, K2, mode="valid")
out2 = np.zeros_like(ref2)
for ry in range(K2.shape[0]):
    T = toeplitz(K2[ry], ref2.shape[1], img.shape[1])         # one Toeplitz per kernel row
    out2 += img[ry:ry + ref2.shape[0]] @ T
err2 = abs(out2 - ref2).max()
print(f"2-D conv 5x7 via one Toeplitz matmul per kernel row: max err vs scipy.signal.correlate2d {err2:.1e}")
assert err2 < 1e-11

# ---- downsample by 2: O(x) = sum_r I(2x + r) K(r)  ->  A_down(y, x) = K(y - 2x) ----
kd = 16
A_down = np.zeros((2 * kd + l, kd))
for x in range(kd):
    A_down[2 * x:2 * x + l, x] = K
seg_in = I[:2 * kd + l]
down_ref = np.array([I[2 * x:2 * x + l] @ K for x in range(kd)])
err_d = abs(seg_in @ A_down - down_ref).max()
print(f"downsample by 2: one (1 x {2 * kd + l}) @ ({2 * kd + l} x {kd}) product per {kd} outputs, max err {err_d:.1e}")
assert err_d < 1e-11

# ---- upsample by 2: O(x) = sum_r I(floor(x/2) + r) K(2r + x%2): two phases, stored innermost ----
Ku = rng.normal(size=16)                                      # 8 taps per phase
n_out = 64
up_ref = np.array([sum(I[x // 2 + r] * Ku[2 * r + x % 2] for r in range(8)) for x in range(n_out)])
A_up = np.zeros((n_out // 2 + 8, n_out))                      # column 2x + dx = phase dx of position x
for x in range(n_out // 2):
    for dx in range(2):
        A_up[x:x + 8, 2 * x + dx] = Ku[dx::2]                 # K_phase(r, dx) = K(2r + dx)
err_u = abs(I[:n_out // 2 + 8] @ A_up - up_ref).max()
print(f"upsample by 2 as a multiphase Toeplitz (phase innermost = output order): max err {err_u:.1e}")
assert err_u < 1e-11

# ---- DCT denoising: per 16x16 tile C = D X D^T, core, X' = D^T C D (four matmuls, fusable into one kernel) ----
N = 16
n = np.arange(N)
D = np.sqrt(2 / N) * np.cos(np.pi * (2 * n[None, :] + 1) * n[:, None] / (2 * N))
D[0] /= np.sqrt(2)
assert abs(D @ D.T - np.eye(N)).max() < 1e-12                 # orthonormal DCT-II matrix
yy, xx = np.mgrid[0:128, 0:128]
clean = np.sin(xx / 9.0) + np.cos(yy / 13.0) + 0.5 * np.sin((xx + yy) / 21.0)
sigma = 0.3
noisy = clean + rng.normal(0, sigma, clean.shape)
den = np.zeros_like(noisy)
max_dct_err = 0.0
for i in range(0, 128, N):
    for j in range(0, 128, N):
        X = noisy[i:i + N, j:j + N]
        C = D @ X @ D.T
        max_dct_err = max(max_dct_err, abs(C - fft.dctn(X, type=2, norm="ortho")).max())
        C[np.abs(C) < 3 * sigma] = 0                          # coring
        den[i:i + N, j:j + N] = D.T @ C @ D
rmse = lambda a: np.sqrt(np.mean((a - clean) ** 2))
print(f"16x16 DCT as matmuls vs scipy.fft.dctn: max err {max_dct_err:.1e}; denoising RMSE {rmse(noisy):.3f} ->"
      f" {rmse(den):.3f}; direct DCT = {2 * N ** 3} MACs per tile per direction ({2 * N} per pixel)")
assert max_dct_err < 1e-12 and rmse(den) < 0.6 * rmse(noisy)


# ---- a model of the structural tensor-core rule (tinygrad codegen/opt/postrange.py: _apply_tc_opt) ----
def tc_matches(in0_ranges, in1_ranges, reduce_ranges):
    """REDUCE(ADD, MUL(in0, in1)) gets a tensor core only if each operand has a range the other lacks."""
    p0, p1 = set(in0_ranges) - set(in1_ranges), set(in1_ranges) - set(in0_ranges)
    return bool(p0) and bool(p1) and bool(reduce_ranges), sorted(p0), sorted(p1)


cases = {
    "matmul C[m,n] = sum_k A[m,k] B[k,n]": ({"m", "k"}, {"k", "n"}, {"k"}),
    "conv, C channels: O[x,co] = sum_{r,ci} I[x+r,ci] W[r,ci,co]": ({"x", "r", "ci"}, {"r", "ci", "co"}, {"r", "ci"}),
    "conv, 1 channel: O[x] = sum_r I[x+r] K[r]": ({"x", "r"}, {"r"}, {"r"}),
    "Toeplitz: O[j,x] = sum_y R[j,y] T[y,x]": ({"j", "y"}, {"y", "x"}, {"y"}),
}
results = {}
for name, (a, b, red) in cases.items():
    ok, p0, p1 = tc_matches(a, b, red)
    results[name] = ok
    print(f"  {'TC   ' if ok else 'no TC'}  {name}   private ranges: in0 {p0}, in1 {p1}")
assert list(results.values()) == [True, True, False, True]

print(f"time {time.perf_counter() - t_start:.2f} s")
print("OK")
