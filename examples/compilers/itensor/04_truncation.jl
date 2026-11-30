# env: julia
# expect-contains: OK
# timeout: 300
# Shows: truncation semantics of svd/factorize in ITensors.jl 0.9.32 (NDTensors truncate!). cutoff is a bound on the
# *relative discarded weight* sum(dropped s^2)/sum(s^2), not a threshold on singular values; maxdim is applied first;
# spec.truncerr reports that relative weight (but an un-normalised sum with use_absolute_cutoff); dense truncation
# splits degenerate pairs; factorize switches from SVD to an eigendecomposition of rho = A A' for cutoff > 1e-12 (the
# small eigenvalues lose precision); and with QN block sparsity a degenerate multiplet straddling the cut is dropped
# whole, so fewer values than maxdim are kept and spec.truncerr under-reports the error (0.0408 reported, 0.0816 made).
using ITensors, LinearAlgebra, Printf, Random
Random.seed!(4)

orth(n) = Matrix(qr(randn(n, n)).Q)
relerr(A, F) = norm(A - F.U * F.S * F.V)^2 / norm(A)^2

# --- dense, a known spectrum with a degenerate pair s4 = s5
s = [1.0, 0.5, 0.25, 1.0e-3, 1.0e-3, 1.0e-6]
i, j = Index(6, "i"), Index(6, "j")
A = ITensor(orth(6) * Diagonal(s) * orth(6)', i, j)
w = s .^ 2 / sum(s .^ 2)
println("relative weights s^2/sum(s^2): ", round.(w; sigdigits = 3))
cases = [
    ("cutoff=1e-7", (; cutoff = 1.0e-7), 5),       # drops only s6 (weight 7.6e-13)
    ("cutoff=1e-6", (; cutoff = 1.0e-6), 4),       # drops s6 and one of s4 = s5 (weight 7.6e-7 each): a split pair
    ("maxdim=3", (; maxdim = 3), 3),
    ("maxdim=5,cutoff=1e-6", (; maxdim = 5, cutoff = 1.0e-6), 4),
    ("mindim=5,cutoff=1e-2", (; mindim = 5, cutoff = 1.0e-2), 5),
]
for (label, kw, expected) in cases
    F = svd(A, i; kw...)
    @printf("%-22s kept %d  spec.truncerr %.4e  ||A-USV||^2/||A||^2 %.4e\n", label, dim(F.u), F.spec.truncerr, relerr(A, F))
    @assert dim(F.u) == expected && isapprox(F.spec.truncerr, relerr(A, F); rtol = 1.0e-6)
end
F = svd(A, i; cutoff = 1.0e-6)
@assert minimum(diag(Array(F.S, F.u, F.v))) ≈ 1.0e-3   # cutoff 1e-6 dropped a singular value of size 1e-3
Fa = svd(A, i; cutoff = 2.0e-6, use_absolute_cutoff = true)   # absolute: each s^2 <= cutoff is dropped
@printf("absolute cutoff 2e-6     kept %d  spec.truncerr %.4e  (raw sum of dropped s^2; relative error %.4e)\n",
    dim(Fa.u), Fa.spec.truncerr, relerr(A, Fa))
@assert dim(Fa.u) == 3 && isapprox(Fa.spec.truncerr, 2.000001e-6; rtol = 1.0e-6) && relerr(A, Fa) < 1.6e-6
@assert svd(A, i).spec.truncerr == 0 && dim(svd(A, i).u) == 6    # no kwargs: thin SVD, nothing dropped

# --- factorize picks QR (nothing to truncate), SVD (cutoff <= 1e-12) or eigen of rho = A A' (cutoff > 1e-12)
s2 = [1.0, 0.1, 1.0e-2, 1.0e-5, 1.0e-7, 1.0e-9]   # weights 1, 1e-2, 1e-4, 1e-10, 1e-14, 1e-18
B = ITensor(orth(6) * Diagonal(s2) * orth(6)', i, j)
isometric(L, l) = norm(L * dag(prime(L, l)) - delta(l, l')) < 1.0e-10
L, R, spec, l = factorize(B, i)
@assert isnothing(spec.eigs) && dim(l) == 6 && isometric(L, l)   # QR: no spectrum at all
L1, R1, spec1, l1 = factorize(B, i; cutoff = 1.0e-12)            # SVD of B
L2, R2, spec2, l2 = factorize(B, i; cutoff = 2.0e-12)            # eigen of B B'
e1 = abs(spec1.eigs[end] - 1.0e-10) / 1.0e-10
e2 = abs(spec2.eigs[end] - 1.0e-10) / 1.0e-10
@printf("factorize: cutoff 1e-12 (SVD) keeps %d, cutoff 2e-12 (eigen) keeps %d; relative error of the kept s^2 = 1e-10: SVD %.1e, eigen %.1e\n",
    dim(l1), dim(l2), e1, e2)
@assert dim(l1) == dim(l2) == 4 && isometric(L1, l1) && isometric(L2, l2)
@assert norm(B - L1 * R1) < 1.0e-6 && norm(B - L2 * R2) < 1.0e-6
@assert e2 > 1.0e-9 && e2 > 100 * e1                            # rho squares the condition number

# --- QN block sparsity: the same spectrum (1, 1/2, 1/3) in two U(1) sectors, so every value is doubly degenerate
q = Index([QN("Sz", 1) => 3, QN("Sz", -1) => 3], "q")
T = ITensor(QN("Sz", 0), q, dag(q'))
for b in 1:3
    T[q => b, q' => b] = 1 / b
    T[q => 3 + b, q' => 3 + b] = 1 / b
end
Lq, Rq, specq, lq = factorize(T, q)                                      # nothing to truncate
@assert isnothing(specq.eigs) && dim(lq) == 6                            # QR for block sparse too (docstring: SVD)
Td = dense(T)
println("     case         kept  reported truncerr  actual error")
for (label, kw, kept_qn, kept_dense) in (("cutoff=0.05", (; cutoff = 0.05), 4, 5), ("maxdim=3", (; maxdim = 3), 2, 3))
    Fq = svd(T, q; kw...)
    Fd = svd(Td, inds(Td)[1]; kw...)
    @printf("QN    %-12s %3d  %16.4f  %12.4f\n", label, dim(Fq.u), Fq.spec.truncerr, relerr(T, Fq))
    @printf("dense %-12s %3d  %16.4f  %12.4f\n", label, dim(Fd.u), Fd.spec.truncerr, relerr(Td, Fd))
    @assert dim(Fq.u) == kept_qn && dim(Fd.u) == kept_dense
    @assert isapprox(Fd.spec.truncerr, relerr(Td, Fd); rtol = 1.0e-8)          # dense: reported = actual
    @assert relerr(T, Fq) > 1.4 * Fq.spec.truncerr                          # QN: under-reported
end
Fq = svd(T, q; cutoff = 0.05)
@assert isapprox(Fq.spec.truncerr, 0.0408; atol = 1.0e-4) && isapprox(relerr(T, Fq), 0.0816; atol = 1.0e-4)
@assert relerr(T, Fq) > 0.05                                              # and the requested cutoff is exceeded
@assert [blockdim(Fq.u, b) for b in 1:nblocks(Fq.u)] == [2, 2]           # each sector dropped its 1/3 together
println("OK")
