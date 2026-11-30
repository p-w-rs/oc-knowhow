# env: tn
# expect-contains: OK
# Shows: TorchSparse++'s view of sparse convolution (MICRO 2023): every dataflow is a dense GEMM with sparse
# global-memory iterators. A 3x3x3 sparse convolution on a random voxel grid, Eq. 1
# x_out_k = sum_delta sum_j 1[p_j = s*q_k + delta] (x_in_j W_delta), computed four ways and checked:
# a dense 3-D convolution (reference), gather-GEMM-scatter (one map M_delta and one GEMM per offset),
# implicit GEMM (output-stationary: one big GEMM whose A-operand loads go through M[n, k], -1 = no neighbour),
# and the same with the map padded to a multiple of the CTA tile (no bounds checks). Also stride 2 (downsampling),
# the MAC counts against dense and im2col, and why sorting rows by neighbour bitmask reduces wasted MMA work
# in implicit GEMM while the sort itself is extra mapping work (the paper's point: mapping can cost up to 50%).
import itertools
import time

import numpy as np

t_start = time.perf_counter()
rng = np.random.default_rng(0)
G, Cin, Cout = 48, 16, 32
ii, jj, kk = np.meshgrid(*[np.arange(G)] * 3, indexing="ij")    # LiDAR-like: surfaces, not random voxels
shell = np.abs(np.sqrt((ii - 24) ** 2 + (jj - 24) ** 2 + (kk - 26) ** 2) - 16) < 0.6     # an object
ground = kk == 2                                                                          # the ground plane
occupied = (shell | ground) & (rng.random((G, G, G)) < 0.9)                               # 10% dropout
P_in = np.argwhere(occupied)                                   # input coordinates p_j (N_in x 3)
N_in = len(P_in)
X = rng.normal(size=(N_in, Cin))
offsets = np.array(list(itertools.product((-1, 0, 1), repeat=3)))   # Delta_3(3): 27 kernel offsets
W = rng.normal(size=(len(offsets), Cin, Cout)) / np.sqrt(Cin)
index_of = {tuple(p): j for j, p in enumerate(P_in)}           # coordinate hash table (the "map search")


def dense_reference(P_out, s):
    """Scatter into a dense grid and convolve densely; read outputs at the output coordinates."""
    grid = np.zeros((G + 4, G + 4, G + 4, Cin))                # zero halo: stride-2 windows may reach index G
    grid[tuple((P_in + 1).T)] = X
    out = np.zeros((len(P_out), Cout))
    for k, d in enumerate(offsets):
        q = s * P_out + d + 1
        out += grid[q[:, 0], q[:, 1], q[:, 2]] @ W[k]
    return out


def build_maps(P_out, s):
    """Output-stationary map M[n, k] = input index of output n's k-th neighbour, or -1."""
    M = np.full((len(P_out), len(offsets)), -1)
    for n, q in enumerate(P_out):
        for k, d in enumerate(offsets):
            M[n, k] = index_of.get(tuple(s * q + d), -1)
    return M


def gather_gemm_scatter(M, n_out):
    out = np.zeros((n_out, Cout))
    for k in range(len(offsets)):                              # host loop over offsets: one GEMM each
        rows = np.nonzero(M[:, k] >= 0)[0]                     # M_delta = {(p_j, q_n)}
        out[rows] += X[M[rows, k]] @ W[k]                      # gather -> dense GEMM -> scatter
    return out


def implicit_gemm(M, cta_m=None):
    """One GEMM of shape (N_out x 27*Cin) @ (27*Cin x Cout); A is never materialized in a real kernel."""
    n_out = len(M)
    if cta_m:                                                  # pad the map instead of bounds-checking rows
        pad = -n_out % cta_m
        M = np.vstack([M, np.full((pad, M.shape[1]), -1)])
    Xz = np.vstack([X, np.zeros((1, Cin))])                    # index -1 reads a zero row
    A = Xz[M].reshape(len(M), -1)                              # A[n, k*Cin + c] = X[M[n, k], c]
    return (A @ W.reshape(-1, Cout))[:n_out]


# submanifold-style stride 1: outputs at the input coordinates
M1 = build_maps(P_in, 1)
ref1 = dense_reference(P_in, 1)
e_ggs = abs(gather_gemm_scatter(M1, N_in) - ref1).max()
e_ig = abs(implicit_gemm(M1) - ref1).max()
e_pad = abs(implicit_gemm(M1, cta_m=128) - ref1).max()
print(f"grid {G}^3, {N_in} active voxels ({N_in / G**3:.1%}), Cin={Cin}, Cout={Cout}, 27 offsets")
print(f"stride 1 vs dense conv: gather-GEMM-scatter {e_ggs:.1e}, implicit GEMM {e_ig:.1e}, padded map {e_pad:.1e}")
assert max(e_ggs, e_ig, e_pad) < 1e-12

# stride 2 (downsampling): output coordinates q = unique(p // 2); the window around 2q always holds an input
P_out2 = np.unique(P_in // 2, axis=0)
M2 = build_maps(P_out2, 2)
ref2 = dense_reference(P_out2, 2)
e_s2 = max(abs(gather_gemm_scatter(M2, len(P_out2)) - ref2).max(), abs(implicit_gemm(M2) - ref2).max())
print(f"stride 2: {len(P_out2)} outputs, both dataflows vs dense conv max err {e_s2:.1e}")
assert (M2 >= 0).any(axis=1).all() and e_s2 < 1e-12

# work: useful MACs (= gather-GEMM-scatter, zero redundancy) vs dense conv vs implicit GEMM
pairs = int((M1 >= 0).sum())
useful = pairs * Cin * Cout
dense = G**3 * len(offsets) * Cin * Cout
dense_im2col = N_in * len(offsets) * Cin * Cout               # implicit GEMM without skipping empty neighbours
print(f"neighbour pairs {pairs} (avg {pairs / N_in:.2f} of 27 per output)")
print(f"MACs: useful {useful:.3e}, dense conv {dense:.3e} ({dense / useful:.0f}x), "
      f"implicit GEMM over all 27 offsets {dense_im2col:.3e} ({dense_im2col / useful:.1f}x)")
assert dense / useful > 20 and dense_im2col > 2 * useful


def tile_waste(M, tile_m, kblock=1):
    """Implicit GEMM skips an offset k for a tile of rows only if all rows lack that neighbour (warp lockstep)."""
    issued = 0
    for r0 in range(0, len(M), tile_m):
        issued += (M[r0:r0 + tile_m] >= 0).any(axis=0).sum() * min(tile_m, len(M) - r0)
    return issued * Cin * Cout


mask = (M1 >= 0) @ (1 << np.arange(27))                        # neighbour bitmask per output row
order = np.argsort(mask, kind="stable")
for tm in (16, 64):
    unsorted_w, sorted_w = tile_waste(M1, tm), tile_waste(M1[order], tm)
    print(f"tile_m={tm}: issued MACs unsorted {unsorted_w / useful:.2f}x useful, sorted by bitmask "
          f"{sorted_w / useful:.2f}x (sorting is an extra mapping kernel)")
    assert useful <= sorted_w <= unsorted_w
# sorting permutes the output rows; results must be scattered back through the permutation
assert abs(implicit_gemm(M1[order])[np.argsort(order)] - ref1).max() < 1e-12

print(f"time {time.perf_counter() - t_start:.2f} s")
print("OK")
