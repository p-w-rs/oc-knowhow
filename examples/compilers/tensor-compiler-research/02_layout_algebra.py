# env: tn
# expect-contains: OK
# Shows: the layout algebras behind tile-level IRs, as small executable models checked by brute force.
# (1) CuTe/Graphene shape:stride layouts: composition computed symbolically (divide out the stride, then take the
#     size) equals function composition; complement and logical_divide; Graphene's Volta quad-pairs as a warp
#     tiled by (4,2):(1,16) with its index expressions.
# (2) Tilus register layouts (thread t, local slot i) -> logical index: local/spatial primitives and the Kronecker
#     product; the mma.m16n8k8 operand A layout = local(2,1).spatial(8,4).local(1,2); associativity, no
#     commutativity, division; the free View of 32 threads x 24 bits as u8 local(3).spatial(32) or as
#     i6 local(2,1).column_spatial(4,8).local(2,1), with the offline weight re-layout that makes it a coalesced load.
# (3) The same mma layout as axis-tagged iterators (a model of TIRx TileLayout semantics: flatten row-major, split
#     across extents, accumulate per axis) and storage() dropping the thread axis.
# (4) An XOR swizzle (CuTe Swizzle<3,3,3>, TIRx 128B mode for fp16) removing 8-way shared-memory bank conflicts.
import itertools
import time
from math import prod

import numpy as np

t_start = time.perf_counter()


# ---------------- (1) CuTe-style layouts (colexicographic: the first mode varies fastest) ----------------
def flat(x):
    return [y for e in x for y in flat(e)] if isinstance(x, tuple) else [x]


def apply(layout, i):
    shape, stride = flat(layout[0]), flat(layout[1])
    out = 0
    for s, d in zip(shape, stride):
        out += (i % s) * d
        i //= s
    return out


def size(layout):
    return prod(flat(layout[0]))


def compose_mode(A, s, d):
    """A o (s:d) for a flattened A: divide d out of A's shape from the left, then keep size s (CuTe's rule)."""
    shape, stride = flat(A[0]), flat(A[1])
    if d == 0 or s == 1:
        return s, 0
    k, rem = 0, d
    shape = list(shape); stride = list(stride)
    while rem > 1:
        if k == len(shape) - 1:                    # the last mode extends indefinitely
            stride[k] *= rem; rem = 1; break
        if rem % shape[k] == 0:
            rem //= shape[k]; k += 1
        elif shape[k] % rem == 0:
            shape[k] //= rem; stride[k] *= rem; rem = 1
        else:
            raise ValueError("stride divisibility violated")
    out_s, out_d, need = [], [], s
    for j in range(k, len(shape)):
        if need == 1:
            break
        if j == len(shape) - 1 or shape[j] % need == 0:
            out_s.append(need if (j == len(shape) - 1 or shape[j] >= need) else shape[j]); out_d.append(stride[j])
            need //= out_s[-1]
        elif need % shape[j] == 0:
            out_s.append(shape[j]); out_d.append(stride[j]); need //= shape[j]
        else:
            raise ValueError("shape divisibility violated")
    return (tuple(out_s) if len(out_s) > 1 else out_s[0]), (tuple(out_d) if len(out_d) > 1 else out_d[0])


def compose(A, B):
    """Composition distributes over B's top-level modes."""
    if isinstance(B[0], tuple):
        modes = [compose(A, (bs, bd)) for bs, bd in zip(B[0], B[1])]
        return tuple(m[0] for m in modes), tuple(m[1] for m in modes)
    if isinstance(B[1], tuple):
        raise ValueError
    return compose_mode(A, B[0], B[1])


def complement(B, M):
    modes = sorted((d, s) for s, d in zip(flat(B[0]), flat(B[1])) if s > 1)
    out_s, out_d, cur = [], [], 1
    for d, s in modes:
        assert d % cur == 0
        if d // cur > 1:
            out_s.append(d // cur); out_d.append(cur)
        cur = s * d
    assert M % cur == 0
    if M // cur > 1:
        out_s.append(M // cur); out_d.append(cur)
    return (tuple(out_s) if len(out_s) != 1 else out_s[0]), (tuple(out_d) if len(out_d) != 1 else out_d[0])


def check_compose(A, B):
    C = compose(A, B)
    assert all(apply(C, i) == apply(A, apply(B, i)) for i in range(size(B))), (A, B, C)
    return C


def logical_divide(A, B):
    C = complement(B, size(A))
    return check_compose(A, ((B[0], C[0]), (B[1], C[1])))


A, B = ((6, 2), (8, 2)), ((4, 3), (3, 1))
C = check_compose(A, B)
print(f"(6,2):(8,2) o (4,3):(3,1) = {C[0]}:{C[1]}  (checked against A(B(i)) for all i)")
assert C == (((2, 2), 3), ((24, 2), 8))
checked = rejected = 0                               # every s:d whose image stays inside A's domain
for A_ in [((4, 4), (4, 1)), ((2, 4, 2), (1, 4, 2)), ((8, 4), (1, 8)), ((6, 2), (8, 2)), ((3, 4, 2), (8, 1, 4))]:
    for s, d in itertools.product([1, 2, 3, 4, 6, 8, 12], [0, 1, 2, 3, 4, 6, 8]):
        if (s - 1) * d >= size(A_):
            continue
        try:
            check_compose(A_, (s, d)); checked += 1
        except ValueError:
            rejected += 1                            # outside the stride/shape divisibility conditions of the rule
print(f"symbolic composition == A(B(i)) for {checked} layouts B = s:d ({rejected} outside the divisibility rules)")
assert checked > 100

comp = complement((4, 2), 16)
print(f"complement(4:2, 16) = {comp[0]}:{comp[1]}")
assert comp == ((2, 2), (1, 8))
cat = ((4, comp[0]), (2, comp[1]))
assert sorted(apply(cat, i) for i in range(16)) == list(range(16))   # (B, complement) is a bijection onto [0, 16)

# Graphene: tile a warp (32:1) with the non-contiguous quad-pair tile (4,2):(1,16)
warp = (32, 1)
qp = logical_divide(warp, ((4, 2), (1, 16)))
print(f"warp / (4,2):(1,16) = {qp[0]}:{qp[1]}   (Graphene prints [4:4].thread.[(4,2):(1,16)])")
assert qp == (((4, 2), 4), ((1, 16), 4))
groups = [sorted(apply(qp, i + 8 * q) for i in range(8)) for q in range(4)]
print("quad-pairs:", groups)
assert groups[0] == [0, 1, 2, 3, 16, 17, 18, 19]
for t in range(32):                                  # the index expressions Graphene generates (Fig. 6)
    qp_idx, quad_idx, qp_hi_lo = (t // 4) % 4, t % 4, (t // 16) % 2
    assert apply(qp, quad_idx + 4 * qp_hi_lo + 8 * qp_idx) == t


# ---------------- (2) Tilus distributed layouts: (thread t, local i) -> logical index ----------------
class TL:
    def __init__(self, shape, T, N, fn):
        self.shape, self.T, self.N, self.fn = tuple(shape), T, N, fn

    def __call__(self, t, i):
        return self.fn(t, i)

    def __mul__(self, g):          # Kronecker product h(t,i) = f(t//Tg, i//Ng) * Sg + g(t%Tg, i%Ng)
        f = self
        assert len(f.shape) == len(g.shape)
        def h(t, i):
            a, b = f(t // g.T, i // g.N), g(t % g.T, i % g.N)
            return tuple(x * s + y for x, s, y in zip(a, g.shape, b))
        return TL([a * b for a, b in zip(f.shape, g.shape)], f.T * g.T, f.N * g.N, h)

    def table(self):
        return {(t, i): self(t, i) for t in range(self.T) for i in range(self.N)}


def unravel(k, shape, column=False):
    dims = list(reversed(shape)) if not column else list(shape)
    out = []
    for s in dims:
        out.append(k % s); k //= s
    return tuple(reversed(out)) if not column else tuple(out)


local = lambda *s: TL(s, 1, prod(s), lambda t, i: unravel(i, s))
spatial = lambda *s: TL(s, prod(s), 1, lambda t, i: unravel(t, s))
column_spatial = lambda *s: TL(s, prod(s), 1, lambda t, i: unravel(t, s, column=True))

mma_a = local(2, 1) * spatial(8, 4) * local(1, 2)
formula = {(t, i): (t // 4 + 8 * (i // 2), 2 * (t % 4) + i % 2) for t in range(32) for i in range(4)}
assert mma_a.shape == (16, 8) and mma_a.table() == formula
assert sorted(formula.values()) == sorted(itertools.product(range(16), range(8)))      # a bijection
print("mma.m16n8k8 operand A: local(2,1).spatial(8,4).local(1,2) == (t/4 + 8(i/2), 2(t%4) + i%2) for all t, i")
a, b, c = local(2, 1), spatial(2, 3), local(1, 2)
assert ((a * b) * c).table() == (a * (b * c)).table()
assert (a * b).table() != (b * a).table()
assert (local(2, 2) * local(1, 2)).table() == local(2, 4).table()   # so local(2,4) / local(1,2) = local(2,2)
print("Kronecker product: associative, not commutative; local(2,4)/local(1,2) = local(2,2)")

# free View: 32 threads x 24 bits = u8 local(3).spatial(32) [96 bytes] = i6 local(2,1).column_spatial(4,8).local(2,1)
u8_layout = local(3) * spatial(32)
i6_layout = local(2, 1) * column_spatial(4, 8) * local(2, 1)
assert (u8_layout.T, u8_layout.N * 8) == (i6_layout.T, i6_layout.N * 6) == (32, 24) and i6_layout.shape == (16, 8)
rng = np.random.default_rng(0)
W = rng.integers(-32, 32, size=(16, 8))              # an int6 weight tile
# offline re-layout: thread t's four i6 values (slots 0..3) packed into 24 bits, stored so that byte 32*i + t is
# thread t's byte i -> one coalesced load of 96 bytes gives every thread its 3 bytes
packed = np.zeros(96, np.uint8)
for t in range(32):
    bits = sum((int(W[i6_layout(t, i)]) & 63) << (6 * i) for i in range(4))
    for i in range(3):
        packed[u8_layout(t, i)[0]] = (bits >> (8 * i)) & 255
# in the kernel: load bytes with the u8 layout, View them as i6 with the i6 layout (no data movement)
W_back = np.zeros_like(W)
for t in range(32):
    bits = sum(int(packed[u8_layout(t, i)[0]]) << (8 * i) for i in range(3))
    for i in range(4):
        v = (bits >> (6 * i)) & 63
        W_back[i6_layout(t, i)] = v - 64 if v >= 32 else v
assert (W_back == W).all()
print("View u8 local(3).spatial(32) -> i6 local(2,1).column_spatial(4,8).local(2,1): int6 tile recovered exactly")


# ---------------- (3) axis-tagged iterators (a model of TIRx TileLayout semantics) ----------------
def tile_layout_apply(iters, shape, coord):
    """iters = [(extent, stride, axis)]: flatten coord row-major, split it across the extents (row-major),
    accumulate extent-index * stride into each axis."""
    x = 0
    for c, s in zip(coord, shape):
        x = x * s + c
    out = {}
    for ext, st, ax in reversed(iters):
        out[ax] = out.get(ax, 0) + (x % ext) * st
        x //= ext
    return out


mma_iters = [(2, 2, "m"), (8, 4, "laneid"), (4, 1, "laneid"), (2, 1, "m")]   # S[(2,8,4,2):(2@m,4@laneid,1@laneid,1@m)]
for (t, i), (row, col) in formula.items():
    assert tile_layout_apply(mma_iters, (16, 8), (row, col)) == {"m": i, "laneid": t}
storage = [it for it in mma_iters if it[2] != "laneid"]                   # storage(): drop thread axes
print(f"TileLayout model == Tilus layout for all 128 elements; storage() keeps {prod(e for e, _, _ in storage)}"
      " registers per lane")
assert prod(e for e, _, _ in storage) == 4

# ---------------- (4) XOR swizzle and shared-memory banks (32 banks x 4 bytes) ----------------
def swizzle_333(off):            # CuTe Swizzle<3,3,3>: XOR bits [6,9) into bits [3,6) of an fp16 element offset
    return off ^ ((off & (0b111 << 6)) >> 3)


def max_conflict(element_offsets):  # 16-byte accesses by 8 threads: worst number of distinct chunks per bank
    banks = {}
    for off in element_offsets:
        b = (off * 2 // 4) % 32
        banks.setdefault(b, set()).add(off * 2 // 16)
    return max(len(v) for v in banks.values())


rows, cols = 8, 64                                   # fp16 tile, 128 bytes per row
column_read = [r * cols + 8 * 3 for r in range(rows)]   # 8 threads read chunk 3 of rows 0..7 (ldmatrix-like)
row_read = [2 * cols + 8 * c for c in range(8)]         # 8 threads read the 8 chunks of row 2
plain = (max_conflict(column_read), max_conflict(row_read))
swz = (max_conflict([swizzle_333(o) for o in column_read]), max_conflict([swizzle_333(o) for o in row_read]))
assert sorted(swizzle_333(o) for o in range(rows * cols)) == list(range(rows * cols))    # a permutation
print(f"bank conflicts (column read, row read): row-major {plain}, Swizzle<3,3,3> {swz}")
assert plain == (8, 1) and swz == (1, 1)

print(f"time {time.perf_counter() - t_start:.2f} s")
print("OK")
