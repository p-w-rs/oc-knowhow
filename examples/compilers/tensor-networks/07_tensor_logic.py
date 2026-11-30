# env: tn
# expect-contains: OK
# Shows: Tensor Logic (Domingos 2025) checked numerically. A Datalog rule is a Boolean einsum followed by a step
# H(x) = [x > 0] (exact); recursion is a fixpoint, and semi-naive evaluation (join only the new tuples) gives the same
# result with less work. Embedding reasoning: a set stored as a superposition of random unit vectors answers membership
# with noise sqrt(N/D); a relation stored in a DxD Tucker core decodes with errors that shrink with D, but needs more
# floats per tuple than a tuple list has integers; one rule applied in embedding space compounds the error. Changing the
# semiring changes the logic: (min,+) iterated to a fixpoint is all-pairs shortest paths (checked against scipy).
import numpy as np
from scipy.sparse.csgraph import shortest_path

rng = np.random.default_rng(11)
H = lambda x: (x > 0).astype(np.int64)

print("== (a) rules = einsum + step ==")
n = 300
Parent = (rng.random((n, n)) < 0.01).astype(np.int64)
np.fill_diagonal(Parent, 0)
Parent = np.triu(Parent)                                       # a DAG
Sister = (rng.random((n, n)) < 0.01).astype(np.int64)
Aunt = H(np.einsum("xy,yz->xz", Sister, Parent))               # Aunt(x,z) <- Sister(x,y), Parent(y,z)
sP = set(zip(*map(list, np.nonzero(Parent))))
sS = set(zip(*map(list, np.nonzero(Sister))))
sA = {(x, z) for (x, y) in sS for (y2, z) in sP if y == y2}    # the same rule as a relational join
print(f"Aunt: {Aunt.sum()} tuples by H(einsum), {len(sA)} by a set join")
assert sA == set(zip(*map(list, np.nonzero(Aunt))))

# Ancestor(x,z) <- Parent(x,z);  Ancestor(x,z) <- Ancestor(x,y), Parent(y,z): forward chaining to the fixpoint
Anc, rounds, naive_work = Parent.copy(), 0, 0
while True:
    rounds += 1
    naive_work += int(Anc.sum())                               # naive: re-join every known tuple each round
    new = H(Parent + np.einsum("xy,yz->xz", Anc, Parent))
    if (new == Anc).all():
        break
    Anc = new
Anc2, delta, semi_work = Parent.copy(), Parent.copy(), 0
while delta.any():                                             # semi-naive: join only the tuples new last round
    semi_work += int(delta.sum())
    delta = H(np.einsum("xy,yz->xz", delta, Parent)) * (1 - Anc2)
    Anc2 = Anc2 + delta
closure, frontier = set(sP), set(sP)
while frontier:
    frontier = {(x, z) for (x, y) in frontier for (y2, z) in sP if y == y2} - closure
    closure |= frontier
print(f"Ancestor: fixpoint after {rounds} rounds, {Anc.sum()} tuples; semi-naive {Anc2.sum()}; set closure "
      f"{len(closure)}; tuples fed into joins: naive {naive_work}, semi-naive {semi_work}")
assert closure == set(zip(*map(list, np.nonzero(Anc)))) and (Anc == Anc2).all() and semi_work < naive_work / 2


def unit_rows(n_obj, D):
    E = rng.standard_normal((n_obj, D))
    return E / np.linalg.norm(E, axis=1, keepdims=True)


print("\n== (b) a set as a superposition S[d] = sum_x V[x] Emb[x,d]; membership score S[d] Emb[a,d] ==")
n_obj = 2000
for N in [10, 100]:
    errs = []
    for D in [64, 256, 1024, 4096]:
        E = unit_rows(n_obj, D)
        sds, means, err = [], [], []
        for _ in range(8):                                     # 8 random sets: one set's |S|^2 fluctuates
            members = rng.choice(n_obj, N, replace=False)
            score = E @ E[members].sum(0)
            mask = np.zeros(n_obj, bool)
            mask[members] = True
            sds.append(score[~mask].std())
            means.append(score[mask].mean())
            err.append(np.mean((score > 0.5) != mask))
        sd, pred = float(np.mean(sds)), np.sqrt(N / D)
        errs.append(float(np.mean(err)))
        print(f"N={N:>3} D={D:>4}: member mean {np.mean(means):.3f}, non-member sd {sd:.3f} vs sqrt(N/D) "
              f"{pred:.3f}, error rate at threshold 1/2: {errs[-1]:.4f}")
        assert abs(sd / pred - 1) < 0.15
    assert all(b <= a for a, b in zip(errs, errs[1:]))

print("\n== (c) a random relation in a DxD core EmbR[i,j] = sum R(x,y) Emb[x,i] Emb[y,j], decoded per pair ==")
n_obj, R_size = 1000, 500
pairs = set()
while len(pairs) < R_size:
    pairs.add(tuple(rng.integers(0, n_obj, 2)))
R = np.zeros((n_obj, n_obj))
for a, b in pairs:
    R[a, b] = 1
wrong = {}
for D in [64, 128, 256, 512]:
    E = unit_rows(n_obj, D)
    Dec = E @ (E.T @ R @ E) @ E.T                              # decode every pair (A,B)
    pred = Dec > 0.5
    wrong[D] = (int(np.sum(pred & (R == 0))) + int(np.sum(~pred & (R == 1)))) / R_size
    print(f"D={D:>3}: wrong tuples / |R| = {wrong[D]:.4f}; core stores {D * D / R_size:6.1f} floats per tuple "
          f"(a tuple list: 2 integers)")
assert all(wrong[b] <= wrong[a] for a, b in zip(sorted(wrong), sorted(wrong)[1:]))
D_ok = min(D for D in wrong if wrong[D] < 0.01)
assert D_ok * D_ok / R_size > 2                                # lossy AND larger for unstructured relations

print("\n== (d) the rule Grandparent = Parent . Parent applied to embedded relations ==")
n_obj = 400
P = np.zeros((n_obj, n_obj))
order = rng.permutation(n_obj)
rank = np.empty(n_obj, int)
rank[order] = np.arange(n_obj)
for c in range(n_obj):                                         # two parents of lower random rank: a DAG
    cands = order[: rank[c]]
    if len(cands) >= 2:
        P[rng.choice(cands, 2, replace=False), c] = 1
GP = (P @ P > 0).astype(float)
fns = []
for D in [64, 256, 1024]:
    E = unit_rows(n_obj, D)
    EmbP = E.T @ P @ E
    Dec = E @ (EmbP @ EmbP) @ E.T                              # join on the shared embedding index, project it out
    pred = Dec > 0.5
    fns.append(np.mean(~pred[GP == 1]))
    print(f"D={D:>4}: Grandparent false-negative rate {fns[-1]:.3f}, false-positive rate {np.mean(pred[GP == 0]):.1e}")
assert fns[0] > 0.2 and fns[-1] < 0.05 and fns[0] > fns[1] > fns[2]

print("\n== (e) semirings: (min,+) 'einsum' iterated to a fixpoint = all-pairs shortest paths ==")
nv = 60
Wt = np.where(rng.random((nv, nv)) < 0.08, rng.uniform(1, 10, (nv, nv)), np.inf)
np.fill_diagonal(Wt, 0.0)
Dist, it = Wt.copy(), 0
while True:                                                    # Dist[i,j] = min_k Dist[i,k] + W[k,j]
    it += 1
    new = np.min(Dist[:, :, None] + Wt[None, :, :], axis=1)
    if np.array_equal(new, Dist):
        break
    Dist = new
ref = shortest_path(np.where(np.isinf(Wt), 0, Wt), method="D", directed=True)
finite = np.isfinite(ref)
print(f"fixpoint after {it} rounds; reachable pairs {finite.sum()}; max |min-plus - Dijkstra| = "
      f"{np.abs(Dist[finite] - ref[finite]).max():.1e}")
assert np.array_equal(np.isfinite(Dist), finite) and np.allclose(Dist[finite], ref[finite])
print("same iteration in (or,and) = reachability, (+,x) = path counting, (max,x) = most probable path")
print("OK")
