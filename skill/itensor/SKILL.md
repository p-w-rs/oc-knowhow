---
name: itensor
description: ITensor in Julia (ITensors.jl, ITensorMPS.jl, ITensorNetworks.jl, the ITensorBase.jl rewrite) and C++ — index identity (tags, prime levels, arrows), contraction and its cost, quantum-number block sparsity, SVD and truncation semantics, MPS gauge, DMRG internals, OpSum to MPO, TDVP and TEBD, belief propagation, autodiff, GPU, updating old code (randomITensor, randomMPS, Sweeps), lessons for new libraries. Load before writing, debugging, speeding up or explaining ITensor code.
keywords: implementation, depth, Dec, 2026, classic, stack, 0.9.34, NDTensors, 0.4.4, 0.22.0, General, 2025, 26, 0.16.18, TensorAlgebra.jl, GradedArrays.jl, MatrixAlgebraKit, registry, frozen, v3, indices, carry, ids, ignores, operations, their, invariants, storage, types, storage-pair, dispatch, path, labels, TTGT, permute, reshape, gemm, 0.4, 1.4, µs, call, depending, machine, left, fold, sequence=automatic, flux, block-pair, plans, threading, qr, eigen, factorize, relative, discarded, weight, switch, above, cutoff, 1e-12, degenerate, multiplets, QN, truncerr, under-report, ProjMPO, KrylovKit, eigsolve, replacebond, noise, compilation, svdMPO, bond, dimension, rank, splitblocks, apply, simple, update, graphs, Zygote, limits, extensions, changes, named, tensors, over, any, array, convergence, TensorKit, design, successor, library, tensor-network, compiler, pitfalls, designing, software, learns
---

# ITensor: indices with identity, and the libraries built on them

Pinned and validated (29 Nov 2026, pins moved 15, 22 and 25 Dec): the **classic** stack ITensors.jl **0.9.34** (with
NDTensors 0.4.35), ITensorMPS.jl **0.4.4** and ITensorNetworks.jl **0.22.0** from Julia's General registry; the
**rewrite** ITensorBase.jl **0.16.18** on TensorAlgebra.jl **0.23.35** and GradedArrays.jl **0.17.47** (resolving
MatrixAlgebraKit 0.6.15, TensorKit 0.17.5 and TensorOperations 5.8.6) from the ITensor registry; C++ ITensor
**v3.2.0** (frozen).
"(verified)" = run with this skill's examples (Julia 1.13.4) on an Apple silicon Mac (macOS arm64), an x86-64 PC
(Linux) and a Jetson AGX Orin (Linux aarch64); the pins of 4 to 25 Dec were re-run on the Mac and the PC only.
Timings are the Mac's unless a table names the platforms; "measured" = timed on the Mac outside the examples.
The code at those tags is the reference; the paper (SciPost Phys. Codebases 4, 2022) has the concepts but dated APIs.
"paper p.N" is a page of that published version (53 pages); the library's copy, `arxiv-2007-14822`, is arXiv v2 (59
pages), where the same text sits up to five pages later. Other library ids: `itensors-source` (with NDTensors and the
docs), `itensor-docs` (docs.itensor.org, incl. the FAQs), `itensormps-source`, `itensornetworks-source`,
`itensor-cpp-source`, `itensorbase-source`, `tensoralgebra-source`, `gradedarrays-source`, `tensorkit-source`,
`matrixalgebrakit-source`, `tensoroperations-source`, `arxiv-2306-17837` (BP gauging), `arxiv-2508-10076` (TensorKit).
Related: **tensor-networks** (the math and algorithms), **tensor-compilers** and **tensor-compiler-research** (lowering,
fusing and scheduling contractions).

## Which stack

| | Classic | Rewrite |
|---|---|---|
| Packages | ITensors 0.9.34 (+ NDTensors 0.4.35), ITensorMPS 0.4.4, ITensorNetworks 0.22.0 | ITensorBase 0.16.18, TensorAlgebra 0.23.35, GradedArrays 0.17.47, ITensorNetworksNext 0.11.5 (install and load together; verified on the Mac) |
| Registry, status | General; maintained; the docs, examples and the 2026 ITensor school use it | ITensorRegistry only; experimental (on 25 Dec 155 registered versions of ITensorBase, 175 of TensorAlgebra, 191 of GradedArrays; new patch tags almost daily); not announced on itensor.org |
| Tensors | NDTensors storage types (Dense, Diag, BlockSparse, …) over CPU or GPU vectors | `NamedTensor` over any `AbstractArray`, or a TensorKit `TensorMap` |
| Symmetries | abelian QNs (U(1), Z_N), at most 4 named charges, arrows | any TensorKitSectors sector (U(1), SU(2), fermionic, anyonic), `dual` instead of arrows |
| Algorithms | DMRG, TDVP, TEBD, OpSum → MPO/TTN, BP, simple update | contraction, factorizations, BP prototypes; no MPS algorithms |

- Use the classic stack for calculations; use the rewrite to study the new design, non-abelian or fermionic symmetric
  tensors and TensorKit interop, with exact pins (`ITensorBase = "=0.16.18"`): minor versions break APIs. Its tags
  are not co-installable: NamedDimsArrays 0.15.10 wants TensorAlgebra 0.9.6, BlockSparseArrays 0.10.40 SparseArraysBase
  0.9, FusionTensors GradedArrays 0.5.2, the legacy-API layer ITensorsITensorBaseCompat ITensorBase 0.10.9.
- Install: `Pkg.add(["ITensors", "ITensorMPS"])`. Rewrite: `Pkg.Registry.add("General")`, then
  `Pkg.Registry.add(url = "https://github.com/ITensor/ITensorRegistry")`, then `Pkg.add("ITensorBase")`; Pkg adds
  General by itself only into a depot without any registry, so adding the ITensor registry first leaves General out.
- Time (verified, fresh depot, Julia already installed): classic instantiate + precompile 69–72 s (176 packages),
  rewrite 194–220 s (82) on the Mac (4 Dec; old and new pins alike); on a Jetson AGX Orin 222 s and 539 s, including
  Julia itself (29 Nov). First calls still compile (measured): first
  `MPO(os, sites)` ≈ 6 s, `random_mps` ≈ 8 s (18 s with QNs), `dmrg` ≈ 7 s; time a second run. `ITensors.compile()`
  builds a PackageCompiler sysimage (since 0.7 it needs `using ITensorMPS, PackageCompiler`).

## Indices carry identity

The design principle: hide what is not in the conceptual algorithm, above all index order, so code mirrors tensor
diagrams; dense and block-sparse tensors are one type whose storage is inspected at run time (paper pp.3–4).
`Index{T}` = `id::UInt64` (random, so parallel code and tensors read from files mix safely, paper p.9), `space::T`
(`Int`, or `Vector{Pair{QN,Int}}` for QN blocks), `dir::Arrow` (`In`/`Out`/`Neither`), `tags::TagSet`, `plev::Int`.

- `i == j` iff id, prime level and tags agree: **not the arrow** (`i == dag(i)`) and **not the space** (an Index with
  the same id and another dimension compares equal; renaming functions must check dimensions, as `replaceinds` does).
  `hash` uses (id, tags, plev). `copy(i) == i`; `Index(2, "i") != Index(2, "i")`; `sim(i)` = same space and tags, new
  id; `prime`/`i'`, `settags`, `addtags`, `noprime` build new values. Primes distinguish temporarily, tags by meaning.
- Tags: at most **4 tags of at most 16 characters** (`GenericTagSet{UInt256,4}`; the paper's "eight characters" is C++:
  7 + NUL), **silently truncated** unless `ITensors.set_strict_tags!(true)`: tags `site_number_0001_x` and
  `site_number_0001_y` both became `site_number_0001`, merging two indices (verified).
- `Index{Int}` is a 192-byte isbits value (verified; measured `==` ≈ 3 ns, `hash` ≈ 50 ns, `prime` ≈ 6 ns). A new Index
  costs ≈ 30 ns since 0.9.33 (verified: 26–32 ns; 0.9.32: 0.97–0.99 µs): `index_id_rng()` became `get!(Xoshiro,
  task_local_storage(), KEY)`; up to 0.9.32 it was `get!(task_local_storage(), KEY, Xoshiro())`, which built a fresh
  entropy-seeded `Xoshiro()` on every call, paid by every `svd`, `qr` and `sim`. `Random.seed!` does not make ids
  reproducible; `Random.seed!(ITensors.index_id_rng(), n)` does (verified).
- Rewrite: `Index = NamedUnitRange{IndexName}` with `IndexName{uuid::UUID, tags::SortedDict{Symbol,Symbol}, plev}` (64
  bytes, unlimited key => value tags; verified). Since 0.16.12 the UUID comes from a task-local `Xoshiro`,
  `ITensorBase.uniquename_rng()` (seed it for reproducible names), not `RandomDevice()`: a new Index costs ≈ 0.21 µs
  instead of ≈ 1.05 µs (measured back to back).

## Operations and their invariants

- `A * B` contracts every pair of equal indices: none shared → outer product; all shared → order-0 ITensor (`scalar(C)`,
  `C[]`). `compute_contraction_labels` compares index pairs with `==` (O(nA·nB)), labels contracted pairs −1, −2, … and
  the rest positive; QN pairs with equal arrows error ("Attempting to contract IndexSet"). Output order = A's
  uncontracted indices, then B's (the NCON convention). Results with ≥ 14 indices print a warning with a backtrace
  (`ITensors.set_warn_order(n)`, `disable_warn_order()`).
- `A + B` needs index sets that are permutations of each other (B is permuted to A's order; QN arrows must match); a
  partial overlap errors ("You are trying to add an ITensor with indices"): elementwise algebra needs a bijection
  between axes, and ITensor never broadcasts over a missing index. `ITensor()` is a universal zero for `+=`.
- `A[i => 2, j => 3]` works in any order; `Array(A, i, j)` fixes an order when leaving ITensor-land, `permute(A, j, i)`
  the memory order; `A * delta(i, l) ≈ replaceind(A, i => l)` (`delta` stores one value; `replaceinds` keeps arrows).
- `combiner(i, k)` has no data and indices `(c, i, k)`, dim(c) = dim(i)·dim(k); contracting it is a permute + reshape (a
  relabel for one index); `dag(C) * (C * T) ≈ T`; on QN indices it sorts and merges equal sectors.
- `dag(T)` conjugates and flips every arrow, so code that conjugates correctly for complex dense tensors is QN-correct
  (paper p.26). `commonind(A, B)` returns `nothing` when there is none (the rewrite errors; use `trycommonind`).

## Storage and dispatch (NDTensors)

`ITensor{tensor::Any}` (untyped on purpose) wraps a fully typed `NDTensors.Tensor{ElT,N,StoreT,IndsT} <: AbstractArray`:

| Storage | Holds | Notes |
|---|---|---|
| `Dense{ElT,DataT}` | one data vector | GPU = the same type with `CuArray`/`MtlArray`/`ROCArray` as `DataT` |
| `Diag{ElT,DataT}` | a diagonal vector, or one scalar (`delta`) | 7 contraction kernels of its own |
| `BlockSparse{ElT,VecT,N}` | **one contiguous** vector + `Dictionary{Block{N},Int}` of offsets | `Block` caches its hash; "a dictionary ... instead of an array" is one reason Julia's QN DMRG beat C++ (paper p.38) |
| `DiagBlockSparse` | diagonal blocks | the S of a QN SVD |
| `Combiner` | no data: permutation and grouping | |
| `EmptyStorage{ElT,StoreT}` | no data; remembers the target storage | `ITensor(i, j)`; allocated on first write |

`contract(t1, labels1, t2, labels2)` checks a `CanContract` trait, computes `contraction_output` (output storage rules
per pair: Diag·Diag stays Diag), then dispatches `contract!` on the storage pair — 38
`contract`/`contract!`/`contract!!` methods and 22 `contraction_output` rules across dense, diag, combiner,
block-sparse, diag-block-sparse and empty storage (NDTensors 0.4.32). That pairwise growth, and the impossibility of
composing "block sparse of diagonal blocks", is what the rewrite escapes. `Expose{Unwrapped,Object}` dispatches on the
innermost array type (a `CuArray` under `Transpose`/`ReshapedArray`) instead of one method per wrapper combination.

## What `A * B` costs

Dense `contract!` (`NDTensors/src/dense/tensoralgebra/contract.jl`, `tensoroperations/contraction_logic.jl`) is a port
of C++ v3's `contract.cc`, down to the field names: (1) a one-element operand scales; `using_tblis()` with equal
BLAS-real eltypes calls TBLIS; no shared index → `outer!`. (2) `compute_contraction_properties!` splits dims into dleft
(A free), dmid (contracted), dright (B free); an operand is "matrix-like" only when its contracted indices are
contiguous at its front or back; if they come in different orders on A and B, **permute the smaller** operand; if C
would need a permutation but A and B are in C's order, compute Bᵀ·Aᵀ; a d² cost model weighs permuting both inputs
against permuting C. (3) `permutedims` (Strided.jl), reshape, `@strided mul!` → BLAS gemm (or Octavian). This is TTGT
(paper p.30); permutation is sub-leading in scaling, but not in practice:

| Float64, OpenBLAS (Apple silicon Mac / x86-64 PC / Jetson AGX Orin) | Result |
|---|---|
| C(i,k) = A(i,j)·B(j,k), all dims n, vs `mul!` (verified) | a fixed ≈ 0.5–0.6 / 0.37–0.39 / 1.3–1.4 µs per call: 46× / 31–34× / 40–43× at n = 2, ≈ 6× at 8, 1.4× / 1.8–1.9× / 1.6× at 32; from n ≈ 128 within 1.0–1.45×, the cost of allocating the result (an allocating `a * b` costs the same, measured) |
| A(i,j,k)·B(k,l,j,m), contracted modes out of order, n = 24 (verified) | 3.7–4.2× / 11.6–15.9× / 3.4–5.9× the bare gemm of the same shape (aligned operands: 1.04–1.08×): the permutation itself takes ≈ 0.16 / 0.6–0.85 / 0.8–1.7 ms next to a gemm of 0.05 / 0.06 / 0.33 ms |
| M(i,j)·N(j,k)·v(k), n = 1000 (verified) | left fold 1e9 + 1e6 flops, 7.8 / 4.5 / 23 ms; `sequence = "automatic"` → `[1, [2, 3]]`, 2e6 flops, 0.24 / 0.28 / 1.3 ms (16–33×) |
| rewrite (ITensorBase `*`, Mac unless noted) | the same: 0.56–0.75 µs at 2×2 in the example, 12–13× `mul!` (x86-64 PC: 0.34 µs, 15×; verified); in a function 0.52 µs with 0.16.10 vs 0.58–0.60 µs with 0.16.4, 4.4× the bare gemm for the permuting case with both (measured back to back, 4 Dec); 0.16.12: 0.67 µs, 15×, in the example (Mac under load, 15 Dec) |

- **Order**: `A * B * C`, `contract(As)` and the rewrite's multi-argument `*` are **left folds**.
  `contract(As; sequence = "automatic")` or the global `ITensors.enable_contraction_sequence_optimization()` call
  `optimal_contraction_sequence`, which exists only after `using TensorOperations` (an extension calling the exhaustive
  `optimaltree`, Pfeifer–Haegeman–Verstraete); before that it throws "Optimal contraction sequence isn't defined".
  Custom trees: `sequence = Any[Any[1, 3], Any[2, 4]]`; `ITensors.contraction_cost(As; sequence)` counts flops.
- **No-transpose backends**: `using TBLIS; ITensors.enable_tblis()` (real BLAS types); on CUDA, loading cuTENSOR.jl
  passes the labels straight to `cuTENSOR.mul!`, falling back to cuBLAS TTGT on a `CUTENSORError`. The paper's
  experimental `enable_combine_contract()` (merge equal-QN blocks before contracting) no longer exists.
- **GPUs**: `using CUDA; cu(A)`, `using Metal; mtl(A)`, `using AMDGPU; roc(A)` swap the storage's array type (docs
  at the tag). Dense contraction on cuBLAS/cuTENSOR, ROCm, Metal; QR/SVD/eigen on cuSOLVER; **on the CPU** (copied back
  and forth): SVD and QL for ROCm (`NDTensorsAMDGPUExt/linearalgebra.jl`), QR, QL, eigen and SVD for Metal
  (`NDTensorsMetalExt`); no Float64 on Metal; block sparse "experimental"; truncation always on the CPU. Verified on an
  AMD Instinct MI350X (ITensors 0.9.32, ITensorMPS 0.4.2, AMDGPU.jl 2.13.1): `C = A(i,j,l) * B(j,l,k)` with n=1024,
  m=64 took 2.5 ms (Float64, 54 TFLOPS) vs 163 ms on the CPU, result storage ROCArray, relative difference 8.6e-15; a
  512×512 `svd`/`factorize` took as long as on the CPU (`svd(cpu(A))`, then `roc` of the factors), `qr` stayed on the
  GPU (rocSOLVER through AMDGPU.jl, 2× faster); DMRG (N=40, maxdim 64) on `roc(H)`, `roc(ψ)` gave
  the CPU energy to 6e-13 but took 1.2 s vs 0.6 s (small bond dimensions are latency-bound). AMDGPU.jl brings its own
  ROCm (HIP, rocBLAS, rocSOLVER, … as Julia artifacts; `AMDGPU.versioninfo()`: "ROCm provider: downloaded
  artifacts"): only the amdgpu kernel driver must be on the machine. The first precompile of the GPU stack took ~3 min.

## Quantum numbers = block sparsity

- `QN("Sz", 1)`, `QN(("N", 1), ("Sz", -1))`, `QN("P", 0, 2)` (Z₂): an `SVector{4,QNVal}` of named integer charges sorted
  by name (modulus 1 = U(1), N = Z_N); names let separately defined spaces combine (spins with bosons). A QN Index has
  `space = [QN(...) => blockdim, ...]` and an arrow (`Out` by default; `dag` → `In`);
  `siteinds("S=1/2", N; conserve_qns = true)` (C++ site sets conserve by default).
- Flux of a block = Σ dir·qn over its indices; a QN ITensor stores only blocks whose flux equals the tensor's flux.
  Construction enumerates every block coordinate (Cartesian product of sector counts) and keeps the matching ones;
  `flux(T)` reads the first stored block and is checked only under `ITensors.enable_debug_checks()`.
- Contraction: `contraction_output` builds a plan with a double loop over the stored blocks of A and B, keeping pairs
  whose coordinates agree on every contracted mode — O(nblocks_A·nblocks_B) per call and no QN arithmetic at all,
  because both tensors order sectors as the shared Index does. Execution groups pairs by output block and runs the
  **dense** `contract!` on each pair (TTGT per block, β = 0, then accumulate); `compute_alpha` is the fermion-sign hook
  (`ITensors.enable_auto_fermion()`, off by default; otherwise OpSum inserts Jordan–Wigner `F` strings).
- Threads over blocks are opt-in: `ITensors.enable_threaded_blocksparse()` (warns unless Strided's threads are off).
  Measured once (N = 100 Heisenberg DMRG, χ ≤ 200, BLAS and Strided at 1 thread, 12 Julia threads on 8 performance + 4
  efficiency cores): 2.6× *slower* than serial; the paper reports 1.5–2× on 2D Hubbard cylinders and better scaling with
  C++'s OpenMP (p.40). The same run with U(1) was 1.7× faster than dense (4.0 vs 6.9 s, energy −44.1277398900 both).
- Why and what it costs [inference]: a QN-conserving tensor is an *equivariant* multilinear map; Schur's lemma makes it
  block diagonal between irreps (flux = the irrep by which it shifts charge, arrows = representation vs dual,
  `dag` = adjoint). D split into q equal sectors costs D³/q² flops and D²/q memory, minus per-block overheads (plan
  scan, ≈ 0.4–1.4 µs per dense kernel call, small-block BLAS). Non-abelian groups (SU(2), as in e3nn) also factor
  each block into multiplicity ⊗ Clebsch–Gordan structure, which TensorKit and GradedArrays store.

## Factorizations and truncation

`svd(A, Linds...; maxdim, mindim, cutoff, use_absolute_cutoff, alg, lefttags, righttags)` → `U, S, V, spec, u, v`
(`spec.eigs` = kept s², `spec.truncerr`): row and column indices are fused with combiners (merging equal QNs: one block
per sector), LAPACK runs on the order-2 Tensor (gesdd, falling back to gesvd and ITensor's own "recursive"), U and V are
split again. Also `qr`, `ql`, `rq`, `lq`, `polar`, `eigen(A, Linds, Rinds; ishermitian)`. No truncation keywords: thin,
untruncated.

`NDTensors.truncate!` (`NDTensors/src/truncate.jl`) on P = s² sorted descending: (1) zero trailing negative weights; (2)
**drop down to `maxdim` first**, accumulating the dropped weight; (3) default relative mode: keep dropping while
truncerr + P[n] ≤ cutoff·ΣP, then truncerr /= ΣP — so **`cutoff` bounds the relative discarded weight**
Σ_dropped(s²)/Σ(s²) = ‖A − Ã‖²_F/‖A‖²_F, not a singular value (cutoff 1e-6 dropped s = 1e-3); absolute mode drops each
P[n] ≤ cutoff and reports the *un-normalised* sum; (4) never below `mindim` or 1; (5) `docut = (P[n] + P[n+1])/2`,
raised by 1e-3·P[n] when the two straddling values are within 1e-3 relative.

- **Degeneracies** (verified). Dense truncation splits degenerate pairs (s₄ = s₅ = 1e-3, cutoff 1e-6 keeps 4: the kept
  vector is an arbitrary element of the degenerate subspace). Block sparse keeps, per block, only values strictly above
  `docut`, so a multiplet straddling the cut is dropped whole: two U(1) sectors with spectrum (1, ½, ⅓) each —
  `maxdim = 3` keeps **2** (true error 0.2653, reported 0.1735); `cutoff = 0.05` keeps 4 with a true error
  **0.0816 > 0.05**, while `spec.truncerr` reports **0.0408** (the error of keeping 5: computed for the global spectrum,
  not recomputed after the per-block cut). The densified matrix keeps 5 and reports truthfully. DMRG prints
  `spec.truncerr` as `maxerr`.
- **`factorize(A, Linds; ortho, cutoff, maxdim, which_decomp, eigen_perturbation, tags)`** → `L, R, spec, l`, the
  workhorse of MPS code. `ortho = "left"` → L = U, R = S·V; `"right"` → L = U·S, R = V; `"none"` → √S on both sides.
  `which_decomp` default (`automatic_cutoff = 1e-12`): nothing to truncate → **QR** (`spec.eigs === nothing`; QN tensors
  too, though the docstring says SVD); cutoff absent or ≤ 1e-12 → **SVD**; **cutoff > 1e-12 → eigendecomposition of
  ρ = A·A†** ("eigen is less precise, so eigen should only be used if a larger cutoff is requested"); any
  `eigen_perturbation` (DMRG noise) forces eigen. ρ squares the condition number: a kept s² = 1e-10 came out with
  relative error 1.6e-7 via eigen vs 1.5e-11 via SVD (verified). DMRG's default cutoff is eps(Float64) (SVD); the common
  `cutoff = 1e-10` silently switches every bond update to eigen.
- Rewrite: MatrixAlgebraKit's `svd_trunc(a, codomain, domain; trunc = (; maxrank, maxerror, atol, rtol))` returns
  `u, s, v, ϵ` with ϵ = **the 2-norm of the discarded singular values** (absolute, not squared, not relative; verified
  ϵ = ‖a − usv‖). Three error conventions in one ecosystem; `factorize` is on the rewrite's "plan to bring back" list.

## MPS, MPO and DMRG (ITensorMPS)

- `mutable struct MPS {data::Vector{ITensor}, llim, rlim}`: sites ≤ llim are known left-orthogonal, ≥ rlim
  right-orthogonal, the centre is unique when rlim − llim = 2. `orthogonalize!(ψ, j)` moves the limits with `factorize`
  (no truncation → QR) and is a no-op when they already bracket j; `random_mps` returns centre 1. Why canonical form
  matters: with isometries on both sides the environment of the centre is the identity, so ⟨ψ|ψ⟩ is one tensor's norm,
  the local DMRG problem is an ordinary eigenproblem, and an SVD of the centre bond is a Schmidt decomposition whose
  truncation is optimal in the global 2-norm (verified: the local ⟨φ|H_eff|φ⟩ equals the global energy to 1e-12).
- `dmrg(H, ψ0; nsweeps, maxdim, mindim, cutoff, noise, observer, outputlevel)`, plus `eigsolve_krylovdim = 3`,
  `eigsolve_maxiter = 1`, `eigsolve_tol = 1e-14`, `write_when_maxdim_exceeds`; per-sweep vectors repeat their last
  entry. The loop of `src/dmrg.jl`, rebuilt in the example and equal to `dmrg` to 6e-15:
  ```julia
  PH = ProjMPO(H); ψ = orthogonalize(ψ0, 1)
  for sw in 1:nsweeps, (b, ha) in sweepnext(length(ψ))       # b = 1…N-1, then N-1…1
      position!(PH, ψ, b)                                     # extend the cached environments L, R
      vals, vecs = eigsolve(PH, ψ[b] * ψ[b+1], 1, :SR; ishermitian = true, tol = 1e-14, krylovdim = 3,
                            maxiter = 1, verbosity = 0)
      replacebond!(PH, ψ, b, vecs[1]; maxdim, cutoff, ortho = ha == 1 ? "left" : "right", normalize = true)
  end
  ```
  The Krylov budget per bond is tiny on purpose: the environment changes at every step (TeNPy defaults to more Lanczos
  steps, paper p.40). Check against ED for N ≤ 14 (verified, open Heisenberg chain N = 12: −5.142090632841, |ΔE| ≤ 2e-14
  dense and U(1)) and with the variance `inner(H, ψ, H, ψ) - inner(ψ', H, ψ)^2` (≈ 1e-13).
- `ProjMPO` = H_eff applied, never formed: `product(P, v) = noprime(v * L * H[b] * H[b+1] * R)`, four pairwise
  contractions per Krylov step, ≈ O(χ³d²D + χ²d³D²) instead of a (χd)⁴ matrix (N = 12, bond 6: 1.7e7 entries vs 10440
  stored in L, H[6], H[7], R; verified). `position!` grows `L = L * ψ[k] * H[k] * dag(prime(ψ[k]))` incrementally.
  Variants: `DiskProjMPO`, `ProjMPOSum` (`dmrg([H1, H2], ψ0; ...)` sums without adding MPOs), `ProjMPO_MPS` (excited
  states: `dmrg(H, [ψ0], ψ1; weight, ...)`). Noise: `noiseterm` = nt·nt† with nt = L·H[b]·φ, White's density-matrix
  perturbation, passed as `eigen_perturbation` (so it forces eigen); it mixes into the new basis states, e.g. QN
  sectors, that the current two-site tensor lacks [standard DMRG]. Observers: `DMRGObserver(; energy_tol, minsweeps)` or
  your own `measure!`/`checkdone!`.
- More: `expect(ψ, "Sz")`, `correlation_matrix(ψ, "S+", "S-")`, `sample!(ψ)`, `truncate!(ψ; maxdim, cutoff)`,
  `add(ψ, ϕ; cutoff)`; MPO × MPS `apply(H, ψ; alg = "densitymatrix" | "naive" | "zipup" | "fit")`; TEBD
  `apply(gates, ψ; cutoff, maxdim)` (distant sites are swapped together with SVD swap gates);
  `tdvp(H, t, ψ; time_step, nsite = 2, maxdim, cutoff)` computes `exp(t * H) * ψ` (real time: `-im * t`) by
  `alternating_update` with KrylovKit `exponentiate`, second order by default (fourth = Forest–Ruth). One-site TDVP
  evolves the site tensor forward and the bond tensor *backward* (the zero-site term) and cannot grow χ: enlarge first
  with `expand(ψ, H; alg = "global_krylov")`. Also `dmrg_x`, `linsolve`.

## OpSum → MPO

`MPO(os, sites)` sorts operators inside terms, merges equal terms, then runs `svdMPO` (`qn_svdMPO` for QN sites). Read
it as an automaton scanning the sites left to right [an interpretation; the code builds matrices]: link state
1 = "finished", the last state = "nothing placed yet", in between = in-progress channels. A bulk tensor of the
Heisenberg chain as the example prints it, rows = left link state, columns = right link state (verified):

```
finished     Id    .     .       .       .       Id: stay finished
Sz placed    Sz    .     .       .       .       Sz, S+, S- in column 1: place the partner and finish the term
S- placed    S+    .     .       .       .       row 5: open a channel (Sz, 0.5S-, 0.5S+) or stay not started (Id)
S+ placed    S-    .     .       .       .
not started  .     Sz    0.5S-   0.5S+   Id
```

For each bond the code numbers the distinct operator strings left of it (rows) and the on-site + right strings
(columns), fills the term coefficients into a matrix, takes its SVD and truncates with `truncate!(P; cutoff = 1e-15)`:
the kept right singular vectors are the channels, so linearly dependent channels merge (the
Chan–Keselman–Nakatani–Li–White compression, paper p.19) and **bond dimension = 2 + rank** (`Index(2 + tdim)`):
Heisenberg 5 = 2 + 3, J1–J2 8 = 2 + 6, uniform all-to-all ZZ 3 = 2 + 1, random all-to-all ZZ 2 + min(n, N − n); the MPO
equals the Kronecker sum to 1e-15 (verified). `qn_svdMPO` does one SVD per QN sector of each bond; the link index gets
one block per sector.

- `splitblocks`: splitting link blocks to size 1 makes MPO tensors sparser (the paper kept it optional, p.40; the
  docstring now calls it the default). At ITensorMPS 0.4.2–0.4.3 the keyword of `MPO(os, sites; splitblocks)` has
  **no effect for QN sites** (the QN branch returns before splitting; for dense sites splitting is a no-op): the
  default and `splitblocks = false` gave the same 120 stored blocks, `splitblocks(linkinds, H)` gave 244 blocks of
  size 1 (verified).
- Alternatives: ITensorMPOConstruction.jl (`MPO_new`): "QR" is "guaranteed to produce MPOs of minimal bond dimension in
  all cases", "VC" (vertex cover) is sparser; OpSum.jl (unregistered): exact MPOs with irrep (SU(2)) bonds as
  TensorMaps.

## ITensorNetworks (general graphs; "pre-release ... moving fast and breaking things")

- `ITensorNetwork{V}` = a `DataGraph` of ITensors on NamedGraphs vertices (any labels, e.g. `(x, y)`);
  `ITensorNetwork(Dict(v => T))` infers edges from shared indices (a set of ITensors already is a graph, paper p.4).
  Graphs: `named_grid((4, 4))`, `named_comb_tree`; `siteinds("S=1/2", g)`. Only `ITensorNetwork` is exported
  (`using ITensorNetworks: logscalar, BeliefPropagationCache, update`); `random_tensornetwork` is test-only.
- Belief propagation: `BeliefPropagationCache` keeps messages on the edges of a partitioned graph; message u → v = u's
  tensors contracted with every incoming message except v → u, normalised; `update(bpc; maxiter, tol)`;
  `scalar(bpc)` = ∏ vertex scalars / ∏ edge scalars. One call:
  `logscalar(tn; alg = "bp", cache_update_kwargs = (; maxiter, tol))`. Default maxiter is 1 on trees and missing on
  loopy graphs ("You need to specify a number of iterations for BP!"). Region contractions use
  `contraction_sequence(...; alg = "optimal")`, so BP and `scalar(tn; alg = "exact")` both need `using TensorOperations`
  ("Try loading a backend package"). Verified on the Ising partition function: exact on a 16-site tree; on a 4×4 grid
  relative error of log Z 8e-5 at β = 0.1, 6e-3 at 0.3, 2.4e-2 at 0.44; a from-scratch 15-line BP on raw ITensors
  matches the library to 1e-9.
- `apply(gate, ψ; envs)`: a two-site gate with BP (product) environments runs `simple_update_bp` (√ and √⁻¹ of the
  messages, absorb, QR off the non-site parts, apply the gate, truncated SVD with `ortho = "none"`, re-absorb √⁻¹);
  non-product environments run `full_update_bp` (variational). The BP gauge is "closely related to known tensor network
  gauging methods" and improves "the widely used simple update" (`arxiv-2306-17837`, abstract).
- `contraction_sequence(tn; alg)`: "optimal" (TensorOperations) or, with OMEinsumContractionOrders, "greedy", "tree_sa",
  "sa_bipartite", "kahypar_bipartite" (no slicing; "Each index in a tensor network must appear at most twice!"). Trees:
  `ttn`, `ttn_svd` (svdMPO generalised to trees), `ProjTTN`, `sweep_solve` with DFS / Euler-tour / TDVP region plans.
  **No PEPS, boundary-MPS or CTMRG** code: a 2D state is a grid network handled by BP and simple update.

## Automatic differentiation (Zygote)

- Rules (ITensors' ChainRulesCore extension): `contract` with pullbacks ȳ·dag(x₂) and dag(x₁)·ȳ (index matching does
  every transpose), `+`, `-`, `dag`, `permute`, constructors, `tr`; one generic pullback for every renaming function
  (rename the indices back); `@non_differentiable` index bookkeeping. ITensorMPS adds `MPS(::Vector{ITensor})`, `inner`,
  `apply(gates, ψ)` and approximate MPO contractions, whose pullbacks run the same truncating code.
- Exact (verified): contraction chains, gradients w.r.t. ITensors (an ITensor comes back), renamings, complex
  intermediates. Failing (verified): `svd`, `qr`, `factorize` → `MethodError: no method matching iterate(::Nothing)`;
  `eigen` → "Not implemented". Mechanism: Zygote matches a rule by positional types, then calls it with keywords, and
  the keyword fallback of `rrule` returns `nothing`. For `svd` the rule is ChainRules'
  `rrule(svd, ::AbstractMatrix{<:Real})` (an order-2 NDTensors Tensor *is* an AbstractMatrix); `qr` (so `factorize`,
  which defaults to QR) and `matrix(T, i, j)` reach ITensors' own keyword-less `rrule(permute, x, a...)` through
  `permute(...; allow_alias = true)`. Workaround for spectral losses: `svdvals(matrix(permute(T, i, j)))` (exact).
- MPS: `Zygote.gradient(ψ -> inner(ψ', H, ψ), ψ)` returns an MPS with *new* link indices (dims [2, 4, 2] for [2, 2, 2]),
  not per-tensor gradients; differentiate through `MPS([ψ[1], t, ψ[3], ψ[4]])` for one tensor (matches central
  differences to 1e-10). Gradients through truncated `apply(gates, ψ; cutoff)` run.
- Theory: U and V are defined up to phases (and rotations inside degenerate subspaces), so only gauge-invariant losses
  have meaningful gradients; SVD/eigen pullbacks contain 1/(sᵢ² − sⱼ²) terms that blow up at degeneracies; truncation
  changes rank discontinuously. The rewrite targets Mooncake (`@zero_derivative` on label bookkeeping) plus
  MatrixAlgebraKit's gauge-aware pullbacks (`degeneracy_atol`, a warning when a cotangent has a gauge-dependent part).

## The rewrite: what changes and why

Stated reasons (the itensor-deconstructed notebook, Feb 2025): NDTensors is "a single large package" whose flat
structure is "monolithic, making it hard to maintain, test, extend, and compose parts"; "Block diagonal tensors should
be a composition of diagonal and block sparse, but that is hard to do with the current design"; it is "Challenging to
generalize to ambitious new types, like non-abelian symmetries, distributed tensors, new GPU types". The answer:
standalone `AbstractArray` packages, composed; an ITensor becomes a named-dims array. ITensorBase.jl's tracking issue
for removed functionality (#5, open since Jan 2025) adds that `apply`/`product` "rely heavily on prime levels and
implicit conventions" and should be rebuilt on "a more general index mapping system", and makes shapes strict
(reshaping "is a lot more subtle" for BlockSparseArrays and FusionTensors). Layers:
TensorAlgebra → ITensorBase → ITensorNetworksNext, GradedArrays a weak dependency (NamedDimsArrays was folded into
ITensorBase).

- **ITensorBase**: `NamedTensor{DimName}{unnamed::Any, names}` wraps any array, untyped so a TensorKit `TensorMap` can
  be the parent; `ITensor = NamedTensor{IndexName}`. `randn(i, j)`, `a[j[2], i[1]]`, `+` aligned by name, `align` (=
  `permute`), `aligned` (lazy). `*` maps names to `Int` labels first (`TensorAlgebra.label_type(IndexName) = Int`: names
  are "far costlier to compare than an integer") and calls `TensorAlgebra.contract`. Operators carry input and output
  names; `apply(x, y)` contracts x's inputs with y's outputs — the replacement for prime-level conventions.
- **TensorAlgebra**: `contract(a1, labels1, a2, labels2; alg) -> (a, labels)` with labels of any type, lowered to
  bipartitioned permutations and `contractpermopadd!(alg, …)`; the algorithm is a value (`MatricizeContract()` = TTGT,
  `TensorOperationsContract(; backend, allocator)`), and "A new algorithm implements `contractpermopadd!` with the
  algorithm as its first argument" (0.23.17–0.23.27 docstring); array families overload that method for their own types
  (GradedArrays does for `MatricizeContract`). Matricization is a set of per-type hooks (`matricizeopcopy`,
  `matricizeopview`, `allocate_output`, `unmatricize`): a dense array becomes a reshape view when its dimensions are
  already in order, others are copied, GradedArrays fuses sectors. 0.23.17 also folds conjugation into contraction:
  `contractop(op1, a1, labels1, op2, a2, labels2)` with `op` = `identity` or `conj`, and a lazy `ConjArray`
  (`conjed(a)`) that is permuted, matricized or contracted without materializing the conjugate; since
  ITensorBase 0.16.17 `conjed(a)` also takes named tensors, so `conjed(a) * b` skips the copy of `conj(a) * b`
  (verified). Factorizations: matricize by a bipartition → MatrixAlgebraKit → unmatricize.
- **GradedArrays**: a sector is a unit range whose length is its dimension (`U1`, `Z{N}`, `SU2`, `SU{N}`, `fZ2`,
  `fU1 = U1 × fZ2`, any TensorKitSectors sector "such as the anyons"); `Index([U1(0) => 2, U1(1) => 3])`; `dual`
  replaces arrows: `conj(x) * y` contracts, two non-dual copies error "Contracted axes do not match" (verified). A
  `GradedArray` is "An array over graded axes, storing only the symmetry-allowed blocks. Its legs are split into a
  codomain and a domain group, so it can also be read as a map between spaces" (0.17.24–0.17.32 docstring): one
  matricized buffer in TensorKit's layout, block diagonal over coupled sectors, codomain legs fused to rows and domain
  legs to columns; permutations (fusion-tree recombination with braiding and fermion signs) and fermionic twists wrap
  that buffer as a TensorKit `TensorMap` and call TensorKit (`arxiv-2508-10076`). With the 25 Dec pins `==`, `≈` and
  `iszero` work on the S of a graded SVD (names in the same order are compared without a permute), and permuting a
  fused matrix whose result fused storage can't hold returns a `GradedArray` instead of an error (verified).
- **Convergence with QuantumKitHub**: GradedArrays is "built on top of, and compatible with, TensorKit.jl",
  factorizations are MatrixAlgebraKit's, and OpSum.jl emits TensorKit `TensorMap`s (with an MPSKit extension).
  FusionTensors.jl (explicit Clebsch–Gordan tensors, LRU-cached recoupling) is stuck on GradedArrays 0.5: TensorKit's
  F/R-symbol route, which also covers anyons, appears to have won [inference].
- **Status**: works — dense named contraction, MatrixAlgebraKit verbs, graded U(1) and fermionic tensors, `TensorMap`
  parents. Missing — `delta`, `splitblocks`, `factorize`, HDF5, network contraction, auto-fermion, every MPS algorithm;
  ITensorNetworksNext's README says "Examples go here."; no date for an ITensors release on the new core.

## C++ ITensor v3.2.0

Last tag 2023-07-17, last push 2024-04-30: the same TTGT heuristics as NDTensors, QN blocks in sorted vectors with
binary search and OpenMP over blocks, `Args` named arguments (`{"Cutoff=", 1E-8}`), AutoMPO, HDF5 shared with Julia, no
GPU, no AD; the prime level lives inside the TagSet. Paper benchmarks (ITensors.jl 0.2.0, Julia 1.6.1, MKL; plots,
pp.36–40): dense TRG equal, CTMRG and dense DMRG faster in Julia ("likely due to ... Strided.jl"), QN DMRG "much more
efficient in the Julia version", block-sparse threading "more effective in the C++ implementation". The FAQ now
(`itensor-docs`): "Julia and C++ offer about the same performance"; reasons to stay on C++ are existing C++ code, its
OpenMP multithreading features, control over memory management and instant start-up times.

## Design lessons for a successor

Keep: (1) identity-carrying indices as the user contract (positional subtraction of the same tensors gave 19.0 instead
of 8.7 in the rewrite example); (2) a label layer that resolves names to integer positions once, over a positional
engine; (3) symmetry data on the axis, so block matching needs no charge arithmetic; (4)
algorithms = contraction + factorization + local Krylov solver + cached environments + callbacks, with an explicit gauge
choice (`ortho`) and cached orthogonality limits; (5) a symbolic front end compiled to tensors (OpSum → MPO/TTN).

Change: (1) interpretive overhead — a dynamic dispatch, a pairwise index scan and an allocation per `*` (≈ 0.4–1.4 µs
depending on the machine, also in the rewrite): record the network, resolve labels and pick the order once, replay a
cached plan; (2) storage-pair dispatch → composable array types behind one narrow contraction-algorithm interface;
(3) hidden decisions (the SVD → eigen switch, QN under-reporting, three error conventions) → a typed truncation
strategy that reports the weight it actually discarded; (4) global flags → algorithm values; (5) contraction order
off by default (16–33× for M·N·v) → always plan, greedy by default, search when large; (6) O(nb²) block-pair scans
at every call on the same structure → hash joins on sector keys, plans cached by index structure, grouped GEMMs for
small blocks; (7) prime-level conventions → explicit input and output legs; (8) silent tag truncation, ≈ 1 µs per
index. Avoid: dozens of incompatible pre-1.0 packages in a private registry; differentiating factorizations without
gauge-aware rules.

| Concept | ITensor | StableHLO / XLA | MLIR linalg | TVM | tinygrad |
|---|---|---|---|---|---|
| binary contraction | `A * B`, labels from equal ids | `dot_general`: contracting dims = positions of shared ids, no batching dims; result = batch, then lhs free, then rhs free (`stablehlo-source` spec) — ITensor's order | `linalg.contract`: one affine map per operand over a shared iteration space, transposes and broadcasts folded into the maps (`mlir-linalg`) | `te.compute` + `te.sum` → a TensorIR block with spatial and reduce iterators | `einsum` → permute/reshape, MUL, REDUCE; rangeify fuses |
| index identity | 64-bit id or UUID | SSA value + positions | affine dims | IterVars | ranges |
| network | ITensor list + sequence tree | dot_generals ordered by the frontend | DAG of linalg ops | Relax dataflow block | lazy UOp graph |

- Gap [inference]: an ITensor label has no batch role (a shared label is always summed and appears at most twice), so
  batched or hyper-edge contractions need an explicit `delta`.
- Compilers help [inference]: fuse permutations into the GEMM (TBLIS/GETT/cuTENSOR-style; 3.4–16× here), fuse chains of
  small contractions (ProjMPO's four per Krylov step, BP messages), grouped GEMMs over QN blocks (as in
  mixture-of-experts kernels), memory planning for environments, order search ≈ schedule search. They struggle with
  data-dependent shapes (each truncated SVD picks a bond dimension: recompile or pad to `maxdim`), ragged run-time block
  structure, library factorizations (SVD on the CPU for ROCm, all of them for Metal), host-side Krylov control flow,
  FP64 accuracy targets
  (variance 1e-13) and combinatorial non-abelian recoupling.

## Pitfalls (verified unless marked)

- `cutoff` is a relative squared-weight budget applied after `maxdim`; above 1e-12 `factorize` (hence DMRG) switches to
  eigen of ρ; QN truncation can keep fewer than `maxdim`, exceed `cutoff` and under-report `truncerr`.
- `i == dag(i)`, equality ignores the dimension, long tags are silently truncated, `Random.seed!` does not fix ids.
- `A * B * C` is a left fold; `sequence = "automatic"`, BP and exact network contraction need `using TensorOperations`.
- `using KrylovKit` next to ITensorMPS makes `orthogonalize` ambiguous (both export it): `using KrylovKit: eigsolve`.
- `os += ...` in a top-level `for` loop of a script fails (soft scope): build an `OpSum` inside a function.
- `inner(ψ, H, ψ)` warns once: write `inner(ψ', H, ψ)`. `MPO(os, qn_sites)` ignores `splitblocks`; QN link-sector order
  varies between runs; `prod(H)` and other ≥ 14-index results warn with a backtrace (`ITensors.disable_warn_order()`).
- `tdvp(H, t, ψ)` computes `exp(t * H) * ψ`: pass `-im * t` for real time [from the docstring].
- Rewrite: `commonind` errors when there is none; `ITensor(a, inds)` no longer reshapes; `svd_trunc`'s ϵ is a 2-norm;
  `TensorAlgebra.contract` returns its labels as a `Vector`. Patch releases rename extension hooks: TensorAlgebra
  0.23.17 calls `has_bipartition`, `is_output_view` and `is_projected` `hasbipartition`, `isoutputview` and
  `isprojected`; the old names stay as deprecated aliases, the new ones do not exist in 0.23.3, so code written
  against the internals of one pin may not load with another.

## Old code to new

| Old (paper, blog posts, model memory) | Classic 0.9.34 / ITensorMPS 0.4.4 | Rewrite (ITensorBase 0.16) |
|---|---|---|
| `randomITensor`, `randomMPS(s, χ)`, `productMPS(s, st)`, `randomMPO` | `random_itensor`, `random_mps(s; linkdims = χ)`, `MPS(s, st)`, `random_mpo` (the old names still work) | `randn(i, j)`; no MPS (planned: `MPS(state, sites)`, `random_mps(...; maxdim)`) |
| MPS code via `using ITensors` alone | `using ITensors, ITensorMPS` (moved in 2024) | — |
| `Sweeps(5)`, `setmaxdim!`, `setcutoff!` | keywords `nsweeps, maxdim, cutoff, noise` (`Sweeps` still accepted) | — |
| `inner(ψ, H, ψ)`, `MPO(ψ::MPS)`, `applyMPO`, `multMPO`, `error_mpoprod` | `inner(ψ', H, ψ)`, `outer(ψ', ψ)`, `apply`/`contract`, `error_contract` | — |
| ITensorTDVP.jl, ITensorGPU.jl, `enable_combine_contract()` | `tdvp` in ITensorMPS, `using CUDA`/`Metal` extensions, removed | Adapt extension |
| tags of 8 characters (paper, C++) | 4 tags × 16 characters | key => value dictionary |
| `Index(2, "i")`, `dim`, `order`, `permute`, `dag`, `hasind`, `commonind` → `nothing` | unchanged | `Index(2; tags = "i")`, `length`, `ndims`, `align`, `dual`/`conj`, `i ∈ inds(a)`, `trycommonind` |
| `svd(A, i; cutoff, maxdim)`, `qr(A, i)`, `factorize` | unchanged | `svd_trunc(a, (i,), (j,); trunc = (; maxrank, maxerror))`, `qr_compact(a, (i,))`; no `factorize` |
| `QN("Sz", 1) => 2`, arrows | unchanged | `U1(1) => 2`, `dual` |
| C++ `Args{"Cutoff=", 1E-8}`, `AutoMPO`, `toMPO` | `cutoff = 1e-8`, `OpSum`, `MPO(os, sites)` | — |

## Examples (each ends with OK)

`01_index_semantics` (identity, errors instead of misalignment, tags, QN arrows, combiner, cost and seeding of ids),
`02_contraction_cost` (overhead vs BLAS, TTGT permutations, left fold vs `"automatic"`), `03_dmrg_vs_ed` (N = 12, dense
and U(1), DMRG rebuilt from its parts), `04_truncation` (cutoff semantics, the SVD → eigen switch, the QN under-report),
`05_opsum_mpo` (automaton table, exactness, 2 + rank, splitblocks), `06_autodiff` (what Zygote differentiates and why
svd and qr fail), `07_rewrite_basics` (ITensorBase, TensorAlgebra, svd_trunc, graded U(1)), `08_bp_networks` (BP on a
tree and a grid, BP from scratch). The classic examples use the folder's Project.toml + Manifest.toml; `07` uses
`next/`, whose `setup.jl` adds General and the ITensor registry to the depot before `Pkg.instantiate()`. Each runs in
7–73 s on an Apple silicon Mac or an x86-64 PC (4 and 15 Dec) and in 30–230 s on a Jetson AGX Orin (29 Nov), mostly
first-call compilation.
