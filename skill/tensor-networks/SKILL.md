---
name: tensor-networks
description: Tensor networks and tensor decompositions from first principles, deep enough to rebuild or supersede today's libraries — index notation, einsum and Penrose diagrams, unfoldings and mode products, CP (NP-hard rank, typical ranks, Kruskal uniqueness, border rank, degeneracy and CP-ALS swamps), Tucker/HOSVD/HOOI, tensor trains / matrix product states (TT-SVD error bound, rounding, TT-matrices/MPOs, tensor cross interpolation), hierarchical Tucker and tree tensor networks, PEPS, MERA and tensor rings, gauge freedom and canonical forms, DMRG as alternating least squares, TEBD and TDVP, Riemannian optimization, contraction order (NP-hard, treewidth, greedy/dp/hyper-optimization with opt_einsum and cotengra, slicing), approximate contraction (boundary MPS, CTMRG, belief propagation), symmetric block-sparse and fusion-tree tensors, automatic differentiation (contraction adjoints, SVD gradients and their 1/gap blow-up, fixed points), machine-learning uses with an honest 2026 status (TT layers, MPS classifiers, Born machines, tensor adapters, LLM compression, expressivity theory), Tensor Logic (Datalog = einsum + step, semirings, embedding reasoning), the software landscape (ITensor, TensorKit, quimb, cotengra, opt_einsum, TeNPy, tensorly, block2, cuTensorNet, TBLIS, CTF, TACO) and how to design a successor: named legs, contraction planning as a compiler pass, storage polymorphism, factorization with truncation, linear-algebra-aware AD, lowering to StableHLO dot_general, MLIR linalg.contract and tensor-core kernels, dynamic bond dimensions. Load before working with tensor networks, MPS/DMRG, tensor decompositions or einsum contraction paths, or before designing a tensor-network library or compiler.
---

# Tensor networks: math, algorithms, systems, and what a successor needs

Why each idea works and where it breaks, for building tensor compilers and superseding today's libraries. "(verified)"
= reproduced by this skill's examples on macOS arm64, Linux x86-64 and a Jetson AGX Orin (Linux aarch64) with Python
3.12, numpy 2.5.5, scipy 1.18.1, opt_einsum 3.4.0, cotengra 0.8.4 and networkx 3.7 (Nov 2026), quoting the Mac's
numbers and timings; other statements come from the cited sources; "inference", "probably" and "not verified" mark
reasoning no source here establishes; repository dates and licenses are as of 29 Nov 2026.
Library ids (`library_search` with `sources=[...]`): foundations `kolda-bader-2009`, `arxiv-1603-03039`,
`arxiv-1306-2164`, `arxiv-2011-12127`, `arxiv-1609-00893`, `arxiv-1708-09165`, `arxiv-1607-01668`,
`tensornetwork-org`, `arxiv-gr-qc-9305007` (Page); formats and algorithms `arxiv-1008-3477`, `arxiv-quant-ph-0310089`
(TEBD), `arxiv-cond-mat-0407066` (PEPS), `arxiv-cond-mat-0512165` (MERA), `arxiv-1408-5056`, `arxiv-1407-2042`,
`arxiv-1805-00055`, `arxiv-2407-02454`; contraction `arxiv-1304-6112`, `arxiv-quant-ph-0511069`, `arxiv-1906-00013`,
`arxiv-quant-ph-0611050`, `arxiv-2002-01935`, `arxiv-2206-07044`, `arxiv-2008-04433`, `arxiv-2306-17837`,
`opt-einsum-joss-2018`; symmetry `arxiv-2508-10076`, `arxiv-1202-5664`; AD `arxiv-1903-09650`, `arxiv-2311-11894`; ML
`arxiv-1509-06569`, `arxiv-1605-05775`, `arxiv-2508-18408` (more in that section); Tensor Logic `arxiv-2510-12269`;
systems `arxiv-2007-14822` (ITensor), `taco-oopsla-2017`, `arxiv-1607-00291` (TBLIS), `halide-pldi13`,
`arxiv-2002-11054` (MLIR), `mlir-linalg`, `stablehlo-source`; source trees `cotengra-source`, `opt-einsum-source`,
`quimb-source`, `tensorkit-source`, `tensoroperations-source`, `matrixalgebrakit-source`,
`omeinsumcontractionorders-source`. Related: **itensor** (the ITensor library), **tensor-compilers** (TVM, tinygrad,
XLA, IREE), **tensor-compiler-research** (recent compiler papers), **stablehlo**, **gpu-kernels**.

## The concept map

```text
TENSOR = array with N named legs ("order" N, not "rank"); NETWORK = tensors + which legs are joined (summed)
├─ ONE PRIMITIVE: contraction + fuse/split of legs; unfolding, ⊗, ⊙ (Khatri–Rao), ∗, mode-n products are views of it
├─ LOW-RANK FORMATS = small networks standing for a huge tensor
│   ├─ CP: sum of R rank-1 terms       unique (Kruskal) · rank NP-hard · a best approximation may not exist
│   ├─ Tucker/HOSVD: core × factors    ranks = unfolding ranks · SVD algorithms · core has r^d entries
│   ├─ trees: TT/MPS (path), HT/TTN    every edge is a cut = a matrix rank → SVD truncation, canonical forms
│   └─ loops: PEPS, MERA, rings        no single-edge cut → no exact canonical form; exact contraction #P-complete
├─ GAUGE: X·X⁻¹ on an edge changes cores, not the tensor → canonical forms (isometries + one centre)
├─ ALGORITHMS: TT-SVD, rounding, TCI (compress) · ALS = DMRG (optimize) · TEBD, TDVP (evolve) · Riemannian steps
├─ CONTRACTION: order is NP-hard, cost ~ exp(width) · greedy/dp/hyper-search · slicing · approximate (BP, boundary MPS)
├─ STRUCTURE: symmetry → block sparsity (abelian) → fusion trees + Wigner–Eckart (non-abelian) → fusion categories
├─ AD: adjoint(contraction) = contraction · SVD/eig adjoints carry 1/(s_i² − s_j²) · fixed points by implicit diff.
├─ ML: TT layers · MPS classifiers, Born machines · CP = shallow, HT = deep (theory) · TT adapters, LLM compression
├─ LOGIC: Datalog rule = Boolean einsum + step; swapping the semiring gives shortest paths, MAP, counting
└─ SYSTEMS: einsum → contraction tree → pairwise kernels (TTGT/GEMM, GETT/TBLIS, cuTENSOR) + factorization kernels
```

## Notation, diagrams and the one primitive

- **Contraction** `C_ik = Σ_j A_ij B_jk` = einsum `"ij,jk->ik"`: the summed indices are exactly those absent from the
  output, so a repeated index kept in the output is elementwise/batch (`arxiv-2510-12269` p.6).
- **A multi-operand einsum is a specification, not an algorithm.** Read literally it is one loop nest over all indices:
  1.8·10²⁴ operations for a 12-site MPS overlap vs 1.6·10⁵ in a good pairwise order (verified, example 04).
  `numpy.einsum` defaults to `optimize=False`, that loop nest (five 24×24 matrices: ~1 s vs 0.2 ms with
  `optimize=True`, verified); tinygrad's `einsum` (master, `mixin/op.py`) also reduces once over one broadcast shape.
- **Diagrams** (`arxiv-1603-03039`): node = tensor, leg = index, joined leg = summed index, open legs = order of the
  result. Matrix notation forces an unfolding before every step (a multi-mode product is
  `Y_(n) = A⁽ⁿ⁾ X_(n) (A⁽ᴺ⁾ ⊗ … ⊗ A⁽ⁿ⁺¹⁾ ⊗ A⁽ⁿ⁻¹⁾ ⊗ … ⊗ A⁽¹⁾)ᵀ`, `kolda-bader-2009` p.462); in a diagram joining two
  nodes visibly costs the product of all distinct leg sizes touching them, and an isometry times its adjoint is a line.
- **Unfoldings differ**: Kolda–Bader's `X_(n)` puts mode-n fibres in columns, column-major (p.460); TT theory uses
  sequential `A_k = reshape(A, Π_{s≤k} n_s, Π_{s>k} n_s)`; NumPy is row-major. Core values (not counts) depend on it.
- **Products as einsums**: mode-2 product `"ijk,lj->ilk"`, Kronecker `"ij,kl->ikjl"` and Khatri–Rao `"ir,jr->ijr"` (+
  reshape), Hadamard `"ij,ij->ij"`; `(A⊙B)ᵀ(A⊙B) = AᵀA ∗ BᵀB` is why CP-ALS inverts only R×R matrices (p.462, p.472).
  Lesson: store legs by name and let a planner choose unfoldings and order (inference).

## Decompositions: what each buys and costs

**CP** `X ≈ Σ_r λ_r a_r ∘ b_r ∘ c_r` (Tucker with a superdiagonal core; `kolda-bader-2009` §3).
- Rank is strange: NP-hard, field-dependent (ℝ vs ℂ), with several *typical* ranks over ℝ: Gaussian 2×2×2 tensors have
  rank 2 with probability π/4 (Bergqvist 2013), else 3 (verified by Monte Carlo: 0.78492 ± 0.00081, example 02).
- Uniqueness is the selling point: unique up to permutation and scaling if `k_A + k_B + k_C ≥ 2R + 2` (Kruskal; k-rank
  = largest k with every k columns independent; p.467–468), unlike matrix factorizations. Hence interpretable factors
  (chemometrics, psychometrics) and identifiable network weights (`arxiv-2508-18408` §VI).
- Ill-posed: `X = a1∘b1∘c2 + a1∘b2∘c1 + a2∘b1∘c1` has rank 3 yet is a limit of rank-2 tensors whose terms grow like α
  (border rank 2; p.469); tensors without a best rank-R approximation can fill a positive volume (p.470), and the best
  rank-1 term need not belong to the best rank-2 fit. Verified: error 9.1e−2 … 9.2e−5 for α = 10 … 10⁴; CP-ALS with
  R = 2 is still at 1.1e−3 after 20 000 sweeps while its largest term grows (7.05) and the two terms turn anti-collinear
  (congruence −0.98), a "swamp"; even at the true rank (R = 3) one start sat at 3e−4 after 300 sweeps (1e−15 at 5000).
- CP-ALS: `A ← X_(1)(C⊙B)(CᵀC ∗ BᵀB)†` per factor, no convergence guarantee; line search, regularization or damped
  Gauss–Newton; choose R with diagnostics such as CORCONDIA (p.471–472). The MTTKRP `X_(n)(⊙ of the others)` dominates:
  compute it as a fused contraction, never by forming the Khatri–Rao product.

**Tucker / HOSVD / HOOI** `X ≈ G ×1 A ×2 B ×3 C`: multilinear ranks are unfolding ranks, computable, and an exact
decomposition with them exists (p.476). HOSVD (leading singular vectors of each unfolding) errs by at most
√(Σ_n Σ_{i>R_n} σ_i(X_(n))²) ≤ √N × best, since no mode's tail exceeds the best error (De Lathauwer et al. 2000, cited
for this "quasi-best approximation property" in `arxiv-1609-00893` p.86, eq. 3.35; Kolda–Bader only say truncated
HOSVD is "not optimal", p.477); HOOI maximizes ‖G‖ because ‖X − ⟦G; A⟧‖² = ‖X‖² − ‖G‖² (p.478). Verified on a noisy
multilinear-rank-5 30⁴ tensor: HOSVD 0.2870 ≤ bound 0.5244, HOOI better only in the sixth digit. Gauge:
`⟦G; A,B,C⟧ = ⟦G ×1 U ×2 V ×3 W; AU⁻¹, BV⁻¹, CW⁻¹⟧` (p.479). The core has Π R_n entries: few modes only.

**Tensor train / MPS** `A(i1…id) = G1(i1) ⋯ Gd(id)`, `Gk(ik)` an `r_{k−1} × r_k` matrix (Oseledets 2011); storage
`Σ n_k r_{k−1} r_k` instead of `Π n_k`; physicists' MPS with bond dimension χ.
- TT ranks are the ranks of the sequential unfoldings (Oseledets Thm 2.1): matrix ranks, computable and stable.
- TT-SVD (sweep: reshape, truncated SVD, keep U, carry SVᵀ) gives `‖A − B‖ ≤ √(Σ ε_k²) ≤ √(d−1) ‖A − A_best‖`; a best
  approximation exists (bounded-rank matrices are closed); `δ = ε‖A‖/√(d−1)` per step guarantees relative error ε.
  Verified: the error equals √(Σ discarded σ²) exactly (dropped parts are orthogonal); rank cap 16 on a random 4⁸
  tensor: 0.9545 ≤ bound 1.4539; untruncated ranks are `min(n^k, n^(d−k))`.
- TT sums, Hadamard products and matvecs are exact with added or multiplied ranks; **rounding** (QR sweep right to
  left, truncated SVDs left to right) recompresses without forming the tensor. **TT-matrix/MPO**: row and column digits
  paired per core; the digit map decides the ranks (`arxiv-1509-06569` p.4). **TCI** builds a TT from sampled entries,
  now with partially rank-revealing LU (xfac, TensorCrossInterpolation.jl; `arxiv-2407-02454`).
- It beats the curse of dimensionality only when unfolding ranks stay small (verified on 6⁸ = 1.68·10⁶ samples):
  `sin(x1+…+x8)` ranks 2 (9 998×), `exp(−‖x‖²)` rank 1 (34 992×), `1/(1+Σx)` ≤ 6 at ε = 10⁻⁶ (1 458×) and ≤ 9 at 10⁻¹⁰
  (676×), while a random tensor keeps near-maximal ranks even at 10 % error and its TT is larger than the array. Leg
  order matters as much: `Π_k M_k[i_k, i_(k+4)]` needs 139 808 TT parameters in natural order, 128 with pairs adjacent.

**Trees and loops.** HT = binary tree, Tucker = star, TT = path (`arxiv-2508-18408` p.4); HT needs `O(dnr + (d−2) r³)`
parameters. Cutting any tree edge splits the open legs in two, so every edge rank is an unfolding rank and every tree
format inherits SVD truncation, quasi-optimality and canonical forms (generalizing Thm 2.1; inference); generic TT/HT
tensors with ranks < r have CP rank ≥ r^{d/2}, the formal "deep beats shallow" gap (p.4). **PEPS** (2D grids;
`arxiv-cond-mat-0407066`), **MERA** (isometries + disentanglers, `arxiv-cond-mat-0512165`; power-law correlations
where an MPS decays exponentially, `arxiv-1605-05775` p.3) and **tensor rings** (closed TT) have no single-edge cuts:
no exact canonical form, and contracting PEPS, like general networks, is #P-complete (`arxiv-quant-ph-0611050`).
Hence **trees are well-posed and CP is not**: tree ranks are matrix ranks, rank-≤r matrices form a closed set, so best
approximations exist and SVDs find them quasi-optimally; CP rank is no matrix rank, its rank-≤R set is not closed
(border rank), and no SVD-like algorithm exists.

| Format | Parameters | Rank computable | Best approximation exists | Guaranteed algorithm | Unique | Use it for |
|---|---|---|---|---|---|---|
| CP | `dnR` | no (NP-hard) | not always | none (ALS heuristics) | yes, under Kruskal | interpretable factors, identifiability |
| Tucker | `dnR + R^d` | yes | yes (closedness; inference) | truncated HOSVD, √d-quasi-optimal | no (gauge) | 3–5 modes, compression |
| TT/MPS | `≤ dnr²` | yes | yes | TT-SVD, √(d−1)-quasi-optimal | no (gauge) | many modes, 1D chains, functions |
| HT/TTN | `O(dnr + dr³)` | yes (edge cuts) | yes (inference) | hierarchical SVD (inference) | no | hierarchical correlations |
| PEPS, MERA, rings | `N p D⁴` for a grid PEPS (inference) | no single-cut ranks | no general result | exact contraction #P-complete | no | 2D physics; approximate only |

## Gauge freedom and canonical forms

- Insert `X X⁻¹` on an internal edge and absorb the factors into the neighbours: the tensor is unchanged, the cores are
  not (verified: the tensor moves by 6·10⁻¹⁶, a core of norm 12.2 by 36.85). Tests, AD and optimizers must use
  gauge-invariant quantities or a fixed gauge.
- **Schmidt decomposition = SVD across a cut** (legs left × legs right): the count of nonzero singular values is the
  smallest bond dimension there; entropy `S = −Σ p log p`, `p_i = s_i²/Σ s_j²`, is 0 for a product state, ≤ log(rank).
  Verified on 12-qubit vectors: product 0, GHZ log 2 at every cut, a random vector 3.652 at the middle cut; Page's
  average for a random state, `Σ_{k=n+1}^{mn} 1/k − (m−1)/(2n)` ≃ ln m − m/(2n) (Page 1993, `arxiv-gr-qc-9305007`), is
  3.659 for m = n = 64. Low entanglement ⇔ small bonds; random data does not compress.
- **Canonical forms**: a left-orthogonal core has `UᵀU = I` as an `(r_{k−1} n_k) × r_k` matrix (right: `VVᵀ = I` on
  `r_{k−1} × (n_k r_k)`); mixed-canonical = left-orthogonal cores left of one centre, right-orthogonal right of it, by
  QR sweeps (`arxiv-1605-05775` eq. 17). The map from the centre to the tensor is then an isometry: `‖ψ‖ = ‖centre‖`,
  the local Gram matrix is I, local problems are ordinary, and truncating the centre's SVD is the global Eckart–Young
  optimum at that bond (p.4). Verified: local condition number 1.000 vs 1.9·10¹⁰ in a random gauge; a χ = 3 cut gives
  exactly the optimum 9468.4 at the centre but 39 034.6 in a random gauge, whose local singular values promised 58.2.
- Errors add in quadrature along a canonical sweep, so a budget ε splits as `ε/√(number of cuts)`. Truncation policies
  (rank, absolute/relative tolerance, discarded weight, predicate) are strategy objects `truncrank`, `trunctol`,
  `truncerror`, `truncfilter` in MatrixAlgebraKit, used by TensorKit since 0.15 (`tensorkit-source`, README).
- Loops: no edge is a cut, so gauging is approximate; belief-propagation gauging is "closely related to known tensor
  network gauging methods" and faster (`arxiv-2306-17837`).

## Algorithms

**DMRG = alternating least squares on cores** (`arxiv-1008-3477`). Minimize `⟨ψ|H|ψ⟩/⟨ψ|ψ⟩` (H an MPO) or `‖Ax − b‖`
over bounded-bond MPS: fix all cores but one (one-site; ALS) or two neighbours (two-site; MALS, Holtz–Rohwedder–
Schneider 2012). With the free part as orthogonality centre the problem is an ordinary eigenproblem `H_eff x = E x`,
solved matrix-free by Lanczos/Davidson from cached left/right environments (four contractions per matvec); two-site
steps re-split by truncated SVD, so bonds adapt (`arxiv-1605-05775` p.3–4). Example 06 is a complete two-site DMRG in
~100 lines (the Heisenberg MPO is a 5×5 automaton emitting each term once). Verified: N = 12, χ = 2/4/8/16/32 → errors
2.4e−1/9.7e−3/4.4e−5/5.9e−8/1.6e−12 vs exact diagonalization, each ~4–12× the largest discarded weight (the standard
diagnostic); N = 40 (2⁴⁰ states) in 0.9 s at χ = 8, 5.5 s at χ = 16; work ~χ³ (GEMM-shaped contractions + a dχ × dχ
SVD). Pitfalls: local minima and stuck symmetry sectors (two-site updates, noise, subspace expansion); warm starts.

**Time evolution and manifolds.** `dψ/dt = −iHψ` grows entanglement, so bonds grow or the state is projected back onto
fixed rank. TEBD (Vidal 2004, `arxiv-quant-ph-0310089`) Trotter-splits a short-range H into two-site gates,
truncating after each. TDVP projects the vector field onto the tangent space of the fixed-rank manifold and splits that
projector site by site (`arxiv-1407-2042`): it handles long-range H, "can be implemented by changing just a few lines"
of DMRG, and DMRG is its infinite-imaginary-time-step limit (`arxiv-1408-5056`). Riemannian optimization uses the same
geometry: project the gradient onto the tangent space, step, retract by rounding (inference: removes gauge
redundancy); Exponential Machines fit 2¹⁶⁰-entry TT weights this way (`arxiv-1605-03795`). One sweep, different local
updates.

## Contraction planning: the part a compiler owns

- **Cost model.** A pairwise contraction costs the product of all distinct leg sizes of the pair and allocates the
  product of the result's open legs; a contraction tree's time is the sum over nodes, its space the largest node
  (`arxiv-1906-00013`). opt_einsum counts a multiply-add as 2, cotengra's `total_flops()` as 1 (verified ratio 2.00).
- **Hardness.** The optimal order is NP-hard to find (`arxiv-1304-6112`); exact contraction is #P-complete in general
  (`arxiv-quant-ph-0611050`). Markov & Shi (`arxiv-quant-ph-0511069` Def. 4.1, Prop. 4.2, Thm 4.5): contracting one
  edge at a time, the best achievable maximum degree is the treewidth of the line graph, within `[(tw−1)/2,
  Δ(tw+1)−1]` of the graph's treewidth for maximum degree Δ; T gates at treewidth d cost `T^{O(1)} exp(O(d))`; planar
  graphs of n nodes have treewidth O(√n). The exponent is a width, not a tensor count. Junction trees, variable
  elimination and database join ordering are close relatives (inference).
- **Schedules in Halide's sense** (`halide-pldi13`; inference): the einsum is the algorithm, the tree plus slicing the
  schedule, with the same tension between parallelism (slices), locality (largest intermediate) and recomputation.
- **Planners.** DP or depth-first search with pruning for small networks (netcon: "a performance increase of several
  orders of magnitude", still optimal, `arxiv-1304-6112`); greedy for speed; for large irregular networks cotengra's
  hyper-optimizer tunes which tree generator to use and its parameters while it searches, then reconfigures subtrees
  (and slices on request) (`arxiv-2002-01935`: ">10,000×" for simulating the Sycamore circuits; `cotengra-source`).
  OMEinsumContractionOrders.jl and its Rust port omeco (`GiggleLiu/omeco`, MIT) claim to beat cotengra at matched 90 s
  budgets, but with cotengra run single-threaded ("its parallel sampling is starved", omeco README): not reproduced.

| Network (verified, example 04) | Order or planner | Cost (opt_einsum units) | Largest intermediate |
|---|---|---|---|
| MPS overlap ⟨ψ\|φ⟩, N = 12, d = 2, D ≤ 16 | hand-made zipper = `optimize="dp"` | 1.59·10⁵ | 512 |
| same | `optimize="greedy"` | 2.17·10⁵ | 512 |
| same | all bra, then all ket, then join | 1.00·10⁶ | 4 096 |
| same | one loop nest over 34 indices (`np.einsum` default) | 1.8·10²⁴ | — |
| closed 6×6 grid, χ = 4 | greedy / dp (4 s) | 10^7.51 / 10^6.37 | 2¹⁶ / 2¹² |
| random 3-regular graph, 60 nodes, χ = 2 | greedy / cotengra, 64 greedy trials (5 s) | 10^6.44 / 10^4.92…10^5.10 | 2¹⁴ / 2¹⁰…2¹¹ |

- **Slicing**: fix some legs, contract each slice independently (parallel, less memory), sum. A sliced leg of size 2
  at best halves the largest intermediate, and work never shrinks. On the 3-regular network (width 10–11), capping it
  at 2⁸ / 2⁶ / 2⁴ cost ×1.2–6.5 / ×2.3–361 / ×65–11 500 the FLOPs with `tree.slice` but ×1.1–1.6 / ×2.0–9.6 / ×9.5–242
  with `tree.slice_and_reconfigure`, which re-optimizes the tree around the slices and was usually, not always, cheaper
  (verified over ~20 runs of a randomized search: quote ranges). Slice sums match the unsliced value to 1e−9.
- **Approximate contraction.** Boundary MPS: contract a 2D network row by row, the boundary kept as an MPS truncated to
  χ (inference: the standard scheme). CTMRG: corner and edge environments of an infinite lattice by absorb-and-truncate,
  O(d³χ³) time, O(d²χ²) memory; TRG: SVD coarse-graining, O(χ⁶) time, O(χ⁴) memory (`arxiv-1903-09650` p.4). BP as a
  PEPS contraction equals the Bethe–Peierls approximation, and the "simple update" is essentially that approximation
  (`arxiv-2008-04433`). Hyper-optimized approximate contraction also searches where to compress (`arxiv-2206-07044`).
  None of these has a general a priori error bound (inference).
- **The MPS lesson**: for structured networks the best order is known by hand (the zipper is the DP optimum); planners
  matter for irregular graphs. Plan once per shape signature and reuse (`oe.contract_expression`, `ContractionTree`).

## Symmetries: block sparsity and fusion trees

- **Abelian (U(1), Z_n)**: legs split into charge sectors; invariant tensors are nonzero only on blocks whose charges
  fuse to the conserved total (`arxiv-2508-10076` p.4). Contraction = GEMMs over matching sector pairs, SVD/QR per
  sector, truncation ranked across sectors (inference): for a compiler, a ragged grouped GEMM known only at run time.
- **Non-abelian (SU(2), SU(N))**: with fusion (Clebsch–Gordan) tensors any invariant map is
  `t = ⊕_{abc} ⊕_μ X^{c;μ}_{ab} ⊗ t̃^{(c,μ;ab)}` (Wigner–Eckart), so only reduced blocks t̃ are stored; with more legs,
  blocks are labelled by fusion trees and permutations or braids act by F- and R-moves on trees, never with explicit
  Clebsch–Gordan arrays (`arxiv-2508-10076` Thm 1, §4–5; QSpace `arxiv-1202-5664`); the gains "can be even larger"
  than abelian block sparsity. Fermionic and anyonic symmetries need fusion categories (N, F, R symbols); per its
  authors TensorKit is the first open-source package supporting categorical ones (p.4, p.6).
- **Support**: TensorKit/MPSKit/PEPSKit all of the above; ITensor abelian quantum numbers (**itensor**); block2 U(1),
  SU(2), point groups; TeNPy abelian; quimb through `symmray`; Cytnx symmetric `UniTensor`.
- **Design lesson**: symmetry belongs to the index spaces (graded spaces with fusion rules), not to arrays; contraction
  and factorization dispatch on space types and loop over blocks (`tensorkit-source`). The same economy in ML
  (inference): equivariant layers are block-diagonal in irrep bases (Schur), E(3) networks use Clebsch–Gordan tensors.

## Differentiation

- **Contractions**: for `C = AB`, `Ā = einsum("ik,jk->ij", C̄, B)`: the adjoint of a contraction is a contraction with
  the output swapped with one input; for a scalar network ∂/∂T is the network without T (its *environment*, what DMRG
  caches) (verified, example 05). The backward pass is another network for the same planner; a tensor-logic program's
  gradient is again one (`arxiv-2510-12269` p.7–8); TT-core gradients are prefix/suffix products (`arxiv-1509-06569`
  eq. 7–10). Checkpoint reverse mode, with renormalization steps as natural checkpoints (`arxiv-1903-09650` §III B).
- **Eigen/SVD**: symmetric `A = UDUᵀ` gives `Ā = U[D̄ + F∘(UᵀŪ − ŪᵀU)/2]Uᵀ`, `F_ij = 1/(d_j − d_i)` (Hellmann–Feynman
  when Ū = 0); the SVD adds `1/(d_j − d_i) ± 1/(d_j + d_i)` terms and complement projectors (`arxiv-1903-09650`
  eq. 3–4), together a `1/(s_j² − s_i²)` factor. Verified with singular values 3, 2 + gap, 2, 1, 0.5, 0.25: the second
  singular vector's derivative is ≈ 0.08/gap (800 at gap 10⁻⁴) and matches the formula; the best rank-2 approximation
  (a cut inside the pair) has a derivative growing 2.5 → 2263, while rank-1 and rank-3 cuts stay at 0.74 and 0.86. Only
  quantities that depend on a basis inside a near-degenerate subspace diverge: keep multiplets together (inference).
- **Fixes**: Lorentzian broadening `1/x → x/(x² + ε)`, ε = 10⁻¹² (`arxiv-1903-09650` p.5; verified: ε = 10⁻⁸ caps
  2.5·10⁵ at 399); the common SVD backward rule is inaccurate when the SVD truncates, by far the dominant error in CTMRG
  gradients (fixes in `arxiv-2311-11894`); fix the SVD sign/phase gauge inside iterations (`arxiv-1903-09650` p.6).
- **Fixed points** `T* = f(T*, θ)`: `θ̄ = T̄*(I − ∂f/∂T*)⁻¹ ∂f/∂θ` by iterating one step's vector–Jacobian products,
  with memory independent of the forward iterations (`arxiv-1903-09650` eq. 7); for a converged eigenvector
  `dE/dθ = ⟨ψ|∂H/∂θ|ψ⟩` needs no backpropagation at all (verified on power iteration).

## Machine learning: what each use is, and its honest status (Nov 2026)

- **TT layers** (`arxiv-1509-06569`): an FC weight stored as a TT-matrix, cores trained directly; VGG-16 fc6
  (25088×4096) shrank 50 972× / 194 622× / 713 614× at ranks 4/2/1 with top-1 error 31.2/31.5/33.3 % vs 30.9 %
  (Table 2). Verified: 2016/528/144 parameters reproduce those factors; core by core equals dense to 9·10⁻¹⁶; at batch
  1 a planner finds an order 2× cheaper than core by core and forming W first is 190× worse; with numpy, 15× fewer
  FLOPs ran 1.6–2.5× *slower* at batch 100 (17–24 vs 590–660 GFLOP/s over runs): chains of small permute+GEMM steps are
  overhead- and bandwidth-bound while one GEMM runs near peak. The paper's own Table 3 (TT ranks 4): one image
  16.1 → 1.2 ms on a CPU (Core i5-4460) and 2.7 → 1.9 ms on a GeForce GTX 980, but 100 images 97.2 → 94.7 ms on the
  CPU and 33 → 12.9 ms on the GPU.
- **MPS classifiers** (`arxiv-1605-05775`): `φ(x) = [cos(πx/2), sin(πx/2)]` per pixel, the 2^N-entry weight tensor as an
  MPS with a label leg, trained by DMRG-like sweeps: MNIST 14×14 0.97 % test error at m = 120; SGD could not match full
  sweeps; reference code last pushed in 2019. **Generative**: MPS Born machines `p(x) = |ψ(x)|²/Z` (Z is one
  contraction; canonical forms give exact sampling; `arxiv-1709-01662`); nonnegative MPS ⇔ HMMs, Born machines ⇔ local
  quantum circuits, locally purified states beat all others considered (`arxiv-1907-03741`); Exponential Machines fit
  all-order interactions with TT weights (`arxiv-1605-03795`).
- **Theory**: convolutional arithmetic circuits are hierarchical factorizations (shallow = CP, deep = HT), and deep nets
  need exponentially large shallow equivalents except on a negligible set (`arxiv-1509-05009`), though not universally
  for ReLU nets (`arxiv-2508-18408` p.13); multiplicative RNNs = TT (`arxiv-1711-00811`); entanglement across a cut
  bounds what a network models (`arxiv-1704-01552`). The 2025 survey (`arxiv-2508-18408`): compression theory is thin,
  results for format-shaped architectures "do not necessarily generalize", and derivative tensors identify 2-layer nets.

| Use | Status | Evidence |
|---|---|---|
| LoRA-style low-rank adapters (a rank-r matrix = a 2-core TT; `arxiv-2106-09685`) | mainstream | inference |
| TT/tensor adapters (LoTR, LoRETTA, TT-LoRA) | papers; LoRETTA reports up to 100× fewer parameters than common PEFT on LLaMA-2-7B | `arxiv-2402-01376`, `arxiv-2402-11417`, `arxiv-2408-01008`; adoption unknown; theory thin (`arxiv-2508-18408` p.8) |
| LLM compression with MPO/TT | vendor result: CompactifAI on LLaMA-7B (with quantization) −93 % memory, −70 % parameters, −2–3 % accuracy | `arxiv-2401-14109`; no independent replication found |
| TT/Tucker/CP layers for CNN/FC compression | faded as a default; quantization, pruning, distillation dominate | inference |
| MPS/TTN classifiers, Born machines | research niche at benchmark scale | `arxiv-1605-05775`, `arxiv-1709-01662` |
| quantum-circuit simulation | very active (cuTensorNet, cotengra, quimb) | `arxiv-2002-01935` |
| tensor cross interpolation of functions, integrals | active; new libraries 2024–25 | `arxiv-2407-02454` |
| theory: expressivity, identifiability, learnability | active | `arxiv-2508-18408` |

## Tensor Logic (Domingos 2025)

`arxiv-2510-12269`: the only construct is the tensor equation; "logical rules and Einstein summation are essentially the
same operation".
- **Exact** (verified, example 07): a relation is a sparse Boolean tensor and a Datalog rule a Boolean einsum plus a
  step `H(x) = [x > 0]`: `Aunt(x,z) ← Sister(x,y), Parent(y,z)` is `A_xz = H(Σ_y S_xy P_yz)` (1 243 tuples, identical
  to a relational join). Recursion is forward chaining to a fixpoint (Ancestor: 8 rounds, 1 374 tuples = the transitive
  closure); semi-naive evaluation (join only last round's new tuples) gives the same result with 1 374 instead of 9 192
  tuples entering joins. Projection = sum over legs, join = product on shared legs, rules with one head are summed (OR
  after H), and ∂LHS/∂(one RHS tensor) = the product of the others (p.5–8).
- **Semirings are the real generalization** (inference): the same fixpoint over (min, +) is all-pairs shortest paths
  (verified against Dijkstra), (∨, ∧) reachability, (+, ×) path counting, (max, ×) MAP; the paper's `max=` projections
  are semiring changes. Graphical models: factor = tensor, marginal = projection, loopy BP = forward chaining (p.9–13).
- **Embeddings** (§5): objects as random unit vectors, a set as their superposition (membership noise √(N/D), verified
  within 5 %), a relation as a D×D Tucker core `Σ R(x,y) e_x e_yᵀ`, a sigmoid temperature from deduction (T → 0) to
  analogy. Verified cost: a random 500-tuple relation over 1 000 objects decodes with wrong tuples = 6.6 % of |R| at
  D = 256 (131 floats per tuple) and none at D = 512 (524 per tuple), where a tuple list stores 2 integers; one embedded
  rule (Grandparent = Parent∘Parent) misses 45 % / 17 % / 1.3 % of tuples at D = 64 / 256 / 1024: errors compound per
  rule unless re-thresholded (the paper's extract-threshold-re-embed step; not tested).
- **Status**: no implementation, experiments or figures (17 pages, 0 figures); "immune to hallucinations at
  sufficiently low temperature" and "exponentially more powerful than retrieval-augmented generation" are asserted, not
  measured; tensor-logic.org has the paper and slides, no code. Third-party code: `activeloopai/tensorlogic` (Python,
  self-described "vibe coded", last push 2025-11-01), `cool-japan/tensorlogic` (Rust + PyO3, last push 2026-11-12), both
  Apache-2.0. Not new (inference): semiring tensor algebra for relations, Datalog as sparse matrix products,
  tensor-product representations (Smolensky 1990, which the paper cites); TensorLog, Logic Tensor Networks and ∂ILP
  are not among its references.
- **Beyond einsum IRs it needs** (inference): fixpoints with semi-naive evaluation, sparse Boolean storage, unions of
  rules, demand-driven evaluation (magic sets), semiring-generic kernels, and join ordering = contraction ordering.

## Software landscape (29 Nov 2026)

| Library | Language | Core idea | Symmetry | Contraction and GPU | Last push | License |
|---|---|---|---|---|---|---|
| ITensors.jl (+ ITensorMPS, ITensorNetworks) | Julia | indices with identity; contraction over shared indices in any order (**itensor**) | abelian QN blocks | pairwise; order planning optional; GPU via package extensions | 2026-11-26 | Apache-2.0 |
| TensorKit.jl (+ TensorOperations, MPSKit, PEPSKit, MatrixAlgebraKit) | Julia | `TensorMap` codomain ← domain between graded spaces; fusion trees | abelian, non-abelian, fermionic, anyonic | `@tensor` with BLAS, cuTENSOR or TBLIS backends; full GPU support ongoing | 2026-11-27 (MPSKit 2026-11-29) | MIT |
| TensorOperations.jl | Julia | `@tensor` index notation, pluggable backends and allocators | via TensorKit | cuTENSOR | 2026-11-25 | MIT |
| OMEinsum.jl + OMEinsumContractionOrders.jl | Julia | einsum with AD; planners in a separate package (+ Rust omeco) | — | CUBLAS or cuTENSOR | 2026-04-16 / 2026-08-25 | MIT |
| quimb | Python | tagged tensor-network graphs; MPS, PEPS, MERA, circuits; DMRG, TEBD | via `symmray` | cotengra; jax/torch through autoray | 2026-11-19 | Apache-2.0 |
| cotengra | Python | contraction trees, hyper-optimizer, slicing, reconfiguration | — | paths for any backend | 2026-11-18 | Apache-2.0 |
| opt_einsum | Python | drop-in einsum with path optimization | — | greedy, dp, optimal; torch/jax/cupy backends | 2026-11-28 | MIT |
| TeNPy | Python | readable MPS algorithms incl. infinite DMRG | abelian charges | hand-written | 2026-11-28 | Apache-2.0 |
| tensorly | Python | CP/Tucker/TT decompositions over many backends | — | backend einsum | 2026-11-27 | BSD-3 |
| TensorNetwork (Google) | Python | node/edge wrapper over JAX/TF/PyTorch/NumPy | abelian | backend | archived, last push 2023-09-04 | Apache-2.0 |
| block2 | C++/Python | quantum-chemistry DMRG, MPO construction, OpenMP/MPI | U(1), SU(2), point groups | block-sparse outer × dense/CSR inner | 2026-11-26 | GPL-3.0 |
| Cytnx | C++/Python | labelled `UniTensor`s with symmetries, `Network` files | yes | pairwise; separate cytnx-cuda | 2026-11-29 | Apache-2.0 |
| cuTensorNet (cuQuantum) | C/Python | GPU path finding, slicing, autotuned plans, intermediate reuse, MPS compression, gradients | — | NVIDIA GPUs, Linux only | repo 2026-11-12 | repo BSD-3 + proprietary headers; SDK under NVIDIA SLA |
| cuTENSOR | C | NVIDIA's pairwise contraction library | — | NVIDIA only | binary only | proprietary: NVIDIA SDK license, apps may ship its `.so`/`.h`, NVIDIA GPUs only |
| TBLIS | C++ | contraction without explicit transposition, fused into BLIS packing | — | CPU | 2026-09-01 | BSD-3 |
| CTF (Cyclops) | C++/Python | distributed (MPI) tensors with sparsity, symmetry, custom element types | permutational | own distributed algorithms | 2026-07-27 | BSD-2-style |
| TACO | C++ | compiler from index notation to fused dense/sparse kernels | — | generated loops; CUDA code generation | 2025-04-14 | MIT |

Also: TensorCrossInterpolation.jl (2026-11-12, MIT), xfac, TensorInference.jl (2026-09-08), GenericTensorNetworks.jl
(2025-07-28), ttpy (2026-09-23), TT-Toolbox (2026-11-25). Dormant: t3f (2021), tntorch (2024, LGPL-3.0), TNML (2019).

Design lessons (inference unless cited): *ITensor* — identity-carrying indices hide order and layout; its rewrite
resolves labels once over a positional engine (**itensor**). *TensorKit* — symmetry in the space type; tensors are
linear maps, so contraction is composition. *opt_einsum, TensorOperations, OMEinsum* — a small front end with swappable
backends is durable; plan once, reuse per shape. *cotengra* — the contraction tree is the IR (searchable, sliceable,
reusable); planners disagree, so keep them pluggable. *quimb, tensorly* — an array-API shim brings AD and GPUs for free.
*Google TensorNetwork* — a wrapper without its own planner, kernels or symmetry did not survive. *cuTensorNet* — one
library plans, slices, autotunes, executes and differentiates. *TBLIS* — "performance approaching that of MM" without
materialized transposes (`arxiv-1607-00291`). *CTF, TACO* — distribution and sparse formats need their own algorithms;
semirings come cheap; TACO plans neither contraction order nor factorizations (`taco-oopsla-2017`).

## Designing a successor

One system unifying tensor compilers (TVM, tinygrad, XLA/StableHLO, IREE) and tensor-network practice (inference).

```text
front end   named-leg expressions: einsum strings, @tensor, diagrams, Tensor Logic rules, operator sums → MPO
network IR  hypergraph of tensors and legs (identity, size static|symbolic|data-dependent, space plain|graded|category,
            dual flag); semiring; factorization nodes (svd/qr/eigh + truncation policy); host loops and fixpoints
passes      gauge tracking · environment caching · plan (order + slicing + compression) · AD · fusion of small chains
tree IR     contraction trees cached by (shape, sector) signature + factorization calls + sweep/Krylov control flow
kernels     per pair: TTGT | GETT/TBLIS-style fused packing | generated tiles (linalg.contract → tiles → MMA);
            block-sparse: grouped GEMM over sector pairs with an indirection table; SVD/QR/eigh from libraries
runtime     plan cache; memory pools for environments; device-resident truncation decisions; multi-device slicing
```

**Requirements.**
1. *Named, typed legs*: identity, size (static, symbolic or data-dependent), space (plain, graded, fusion category),
   dual flag, tags; contraction matches identities; einsum letters are surface syntax, resolved to positions once.
2. *Planning as a first-class pass*: DP for small networks, greedy/partitioning/annealing/hyper-search for large ones;
   costs for FLOPs, memory, transposition traffic and slicing; plans cached by shape; slicing chosen with the tree
   (×1.1–1.6 vs ×1.2–6.5 above); environments reused across steps.
3. *Storage polymorphism, one algebra*: dense, diagonal, block-sparse, fusion-tree, sparse (TACO), lazy factored
   operands (CP/TT/MPO); semiring element types (ℝ, ℂ, Boolean, tropical, log); no N×N storage-pair dispatch (a main
   reason for ITensor's rewrite, **itensor**).
4. *Factorization with truncation as an op*: svd/qr/eigh/polar over a bipartition of named legs, returning new bond
   legs; declarative, block-aware truncation that keeps multiplets together and reports the discarded weight; tracked
   gauge state (isometries, centre); tests that compare gauge-invariant quantities, never raw cores.
5. *AD that knows linear algebra*: contraction adjoints through the same planner; SVD/eigh/QR rules with the truncation
   fix and broadening; implicit differentiation of fixed points; checkpointing; complex numbers.
6. *Shape dynamism*: every truncated SVD picks a new bond dimension; instead of recompiling per shape (XLA), pad to
   MMA-tile buckets with masks (≤ 2× waste per leg), use symbolic shapes (TVM Relax, IREE), JIT-and-cache per shape
   (the Julia way) or fix χ_max (**tensor-compilers**).
7. *Precision as correctness*: DMRG tolerances of 1e−10…1e−12 (example 06 reaches 1.6e−12) need fp64 or careful mixed
   precision; JAX/XLA f32 matmuls on NVIDIA GPUs are TF32-like by default (**tensor-compilers**); IREE demotes f64 to
   f32 unless given `--iree-input-demote-f64-to-f32=false` (verified, example 09); Metal has no fp64.
8. *Host algorithms are part of the program*: compile or replay sweeps, Krylov solvers and convergence tests, since
   per-call dispatch (≈ 0.4–1.4 µs per contraction in ITensors.jl, depending on the machine, **itensor**) dominates
   small blocks.

**Lowering a contraction** (`stablehlo-source` spec › dot_general; `mlir-linalg` › linalg.contract):

| Concept | Tensor-network library | StableHLO / XLA | MLIR linalg | TVM | tinygrad |
|---|---|---|---|---|---|
| pairwise contraction | `A * B` over shared legs (ITensor), `@tensor` | `dot_general`: contracting dims = shared legs absent from the output, batching dims = shared legs kept; result order batch, lhs free, rhs free | `linalg.contract`: one affine map per operand over a shared iteration space; parallel vs reduction inferred "like for einsums"; transposes and broadcasts folded into the maps | `te.compute` + `te.sum` → a TensorIR block with spatial and reduce iterators | `einsum` → permute to one broadcast shape, multiply, reduce; rangeify fuses it into one kernel |
| leg identity | an id per index | SSA values + positions | affine dims (positional) | IterVars | ranges after rangeify |
| network | tensors + a contraction tree | a sequence of `dot_general`s chosen by the front end | a DAG of linalg ops | a Relax dataflow block | the lazy UOp graph |
| transposition | permute + GEMM (TTGT) | layout assignment, dot canonicalization | in the maps; packing during tiling | schedules, tensorize | movement ops become index arithmetic |

```mlir
// example 08's label layer prints the dot_general lines; example 09 compiles all three with IREE 3.14 and checks them
// against numpy.einsum (in f64 only with --iree-input-demote-f64-to-f32=false)
// named legs (b,s,c) x (b,s,d) -> (c,d): two contracting legs, no batch
%r = stablehlo.dot_general %a, %b, contracting_dims = [0, 1] x [0, 1]
       : (tensor<3x2x4xf64>, tensor<3x2x5xf64>) -> tensor<4x5xf64>
// a leg shared AND kept is a batch dim: (z,i,j) x (z,j,k) -> (z,i,k)
%r = stablehlo.dot_general %a, %b, batching_dims = [0] x [0], contracting_dims = [2] x [1]
       : (tensor<4x5x6xf64>, tensor<4x6x7xf64>) -> tensor<4x5x7xf64>
// j indexes both inputs but not the output, so it is a reduction; the result accumulates into %C
%D = linalg.contract indexing_maps = [affine_map<(z, i, k, j) -> (z, i, j)>, affine_map<(z, i, k, j) -> (z, j, k)>,
                                      affine_map<(z, i, k, j) -> (z, i, k)>]
       ins(%A, %B : tensor<4x5x6xf64>, tensor<4x6x7xf64>) outs(%C : tensor<4x5x7xf64>) -> tensor<4x5x7xf64>
```
- ITensor-style labels have no batch role (a label shared by two tensors is summed and may appear at most twice), so
  batch and hyper-edges need explicit copy (δ) tensors, while einsum and `dot_general` have batch dims. Labels vanish at
  lowering; the label layer only computes permutations. In MLIR (`arxiv-2002-11054`) a network dialect with named legs
  and factorization ops would sit above linalg and lower through a planning pass.

**Kernels.** Three strategies per pair, chosen by cost: TTGT (permute + GEMM; the copies made an out-of-order
contraction cost 3.4–16× the bare GEMM at n = 24 in ITensors.jl, depending on the machine, **itensor**),
GETT/TBLIS-style transposition fused into GEMM packing (`arxiv-1607-00291`), or kernels generated from an
iteration-space IR (linalg.contract → tiles → MMA; TACO for sparse operands, `taco-oopsla-2017`). Fuse chains of small
contractions (an `H_eff` matvec is four); batch sector pairs into grouped GEMMs (as mixture-of-experts kernels do);
use tensor cores only within the precision budget; FLOPs are not time (example 08). SVD/QR/eigh are library calls
that often synchronize with the host and on some GPU vendors are missing or slower than on the CPU (ITensor runs SVD
on the CPU for ROCm and every factorization on the CPU for Metal, **itensor**); randomized SVD turns most of their
work into matmuls.

**What recent compiler research offers** (inference; **tensor-compiler-research**): GEMM-chain fusion, since for
χ ≲ 128 an MPS–MPO–MPS chain keeps its intermediates on chip (Graphene's regime, `graphene-asplos23`), and beyond that
fusion through distributed shared memory (`arxiv-2512-12949`); order search kept in a dedicated DP: Trinity encodes
associativity as rewrite rules (`trinity-asplos26`), HARDBOILED left it out to avoid e-graph blow-up
(`arxiv-2512-02371`), and the number of orders grows like the Catalan numbers; shape-generic
kernels padded to tile multiples and dense microkernels with sparse iterators for block sparsity (`arxiv-2311-12862`),
kernels picked by binning (`arxiv-2512-12949`), run-time lookup tables (`arxiv-2503-20313`); device-resident scalars
so SVD steps fit captured graphs (`grace-osdi26`); online renormalization with repair terms (`arxiv-2510-08726`);
low-precision storage of environments (`ladder-osdi24`; validate per algorithm); fission along a bond to cut peak
memory (`magis-asplos24`); all-gather + GEMM and GEMM + reduce-scatter overlap across devices (`arxiv-2503-20313`).

**Hard open problems.**
1. Joint planning of order and compression under an error budget; only heuristics exist (`arxiv-2206-07044`).
2. Certified error control for loopy networks: BP, boundary MPS and CTMRG have no general a priori bounds.
3. Fast, accurate, differentiable truncated SVD on accelerators for many small or block-structured matrices.
4. GPU execution of fusion-tree tensors: host-side F/R moves plus thousands of small GEMMs (`arxiv-2508-10076`).
5. Planner quality and speed for very large networks; vendors report conflicting winners.
6. Choosing network shape and leg order for data (pixel order, digit maps): little theory, large effects (example 01).
7. Training TN-parameterized models with minibatch SGD as well as with full sweeps (`arxiv-1605-05775` p.5).
8. One semantics for sparse relational recursion and dense differentiable algebra (Tensor Logic's unbuilt core).

## Pitfalls

1. `numpy.einsum` without `optimize=` runs one loop nest over all indices; pass `optimize=True`/`"dp"` or opt_einsum.
2. Truncating a non-canonical core (4× the optimal error, its estimate 670× too small) or comparing raw cores across
   runs, libraries or gauges: move the centre first, and compare gauge-invariant quantities.
3. Reading diverging, anti-collinear CP components as slow convergence: it is degeneracy; lower R or use Tucker/TT.
4. Moving cores between column-major (Kolda–Bader, MATLAB) and row-major (NumPy) conventions without permuting.
5. Blaming the format before the leg order (139 808 vs 128 TT parameters for one tensor), or expecting random data to
   compress: look at the unfolding spectra first.
6. Differentiating an SVD near degenerate singular values (~1/gap) without broadening, the corrected truncation rule,
   multiplet-preserving cuts and a fixed sign gauge.
7. Mixing cost units: opt_einsum counts a multiply-add as 2, cotengra's `total_flops()` as 1.
8. cotengra 0.8.4 (verified, example 04): the search is randomized, and three runs with `seed=7` gave three different
   trees (e.g. 10^4.68, 10^4.75, 10^4.78), so test inequalities; `methods=["labels"]` started a pool of one worker per
   CPU thread (12 on a 12-core Mac, 24 on a 24-thread PC) despite `parallel=False` (guard scripts with
   `if __name__ == "__main__":`, as macOS spawns workers by re-importing the main module); `kahypar` trials fail
   without the `kahypar` package.
9. Contracting 2.6·10⁵ slices one by one from Python took about 80 s: slice only as far as memory requires.
10. One-site DMRG cannot grow bonds; TF32-like default f32 matmuls (JAX/XLA on NVIDIA) break DMRG-level tolerances.
11. Reading a TT layer's FLOP savings as speed (example 08).

## Examples (each ends with OK)

`01_tt_svd` (TT-SVD error accounting, bound, quasi-optimality; smooth vs random data; leg order), `02_cp_degeneracy`
(border rank, CP-ALS swamps, typical ranks π/4, Tucker/TT of the same tensor, HOSVD vs HOOI), `03_gauge_canonical`
(gauge, canonical forms, conditioning, optimal vs non-canonical truncation, entanglement), `04_contraction_order`
(zipper vs naive orders, numpy.einsum's default, greedy vs dp vs cotengra, treewidth, slicing, cotengra's seed and
worker pitfalls), `05_autodiff` (contraction adjoints, environments, the SVD's 1/gap blow-up, broadening,
Hellmann–Feynman), `06_dmrg` (MPO automaton, two-site DMRG vs exact diagonalization, N = 40), `07_tensor_logic`
(rules = einsum + step, fixpoints, semi-naive evaluation, embeddings, semirings), `08_tt_layer_lowering` (named legs
→ dot_general, linalg.contract, TTGT; TT-layer parameters, planning, FLOPs vs time), all in the Pixi environment
`tn`, each under 25 s on an Apple silicon Mac or an x86-64 PC and under 45 s on a Jetson AGX Orin;
`09_lowering_iree` (environment `openxla`: the lowering snippet compiled with IREE 3.14 for the CPU against
numpy.einsum; f64 rejected by the default build, exact with `--iree-input-demote-f64-to-f32=false`).
