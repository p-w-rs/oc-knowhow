# env: julia
# expect-contains: OK
# timeout: 400
# Shows: DMRG (ITensorMPS 0.4.2) checked against exact diagonalization on the open S=1/2 Heisenberg chain, N=12 (Hilbert
# space 4096): energy and variance <H^2> - <H>^2, dense and with U(1) quantum numbers; what dmrg() does inside, rebuilt
# in a dozen lines from its parts (ProjMPO = H_eff applied as 4 pairwise contractions and never formed, KrylovKit
# eigsolve with krylovdim 3 and maxiter 1, replacebond! = factorize with the ortho side of the sweep direction); and why
# canonical form matters (at the orthogonality centre <psi|H|psi> is a local quadratic form).
using ITensors, ITensorMPS, LinearAlgebra, Printf, Random, SparseArrays
using KrylovKit: eigsolve          # `using KrylovKit` would make `orthogonalize` ambiguous (KrylovKit exports one too)
Random.seed!(1234)
N = 12

# --- exact diagonalization: sparse Kronecker sum, Lanczos via KrylovKit
sz = sparse([0.5 0.0; 0.0 -0.5]); sp = sparse([0.0 1.0; 0.0 0.0]); sm = sparse([0.0 0.0; 1.0 0.0])
site_op(o, j) = reduce(kron, [n == j ? o : sparse(1.0I, 2, 2) for n in 1:N])
Hed = spzeros(2^N, 2^N)
for j in 1:(N - 1)
    global Hed += site_op(sz, j) * site_op(sz, j + 1) +
        0.5 * (site_op(sp, j) * site_op(sm, j + 1) + site_op(sm, j) * site_op(sp, j + 1))
end
t_ed = @elapsed vals, _, info = eigsolve(Hed, randn(2^N), 1, :SR; ishermitian = true, tol = 1.0e-12, krylovdim = 40)
E_ed = vals[1]
@printf("ED: E0 = %.12f (KrylovKit on a sparse %d x %d matrix, %.1f s)\n", E_ed, 2^N, 2^N, t_ed)

# --- DMRG, dense and U(1)
function heisenberg(sites)
    os = OpSum()
    for j in 1:(length(sites) - 1)
        os += "Sz", j, "Sz", j + 1
        os += 0.5, "S+", j, "S-", j + 1
        os += 0.5, "S-", j, "S+", j + 1
    end
    return MPO(os, sites)
end
neel(n) = isodd(n) ? "Up" : "Dn"
results = Dict{Bool, Any}()
for conserve_qns in (false, true)
    sites = siteinds("S=1/2", N; conserve_qns)
    H = heisenberg(sites)
    psi0 = random_mps(sites, neel.(1:N); linkdims = 4)
    t = @elapsed E, psi = dmrg(H, psi0; nsweeps = 10, maxdim = [10, 20, 40, 64], cutoff = 1.0e-14, outputlevel = 0)
    var = inner(H, psi, H, psi) - inner(psi', H, psi)^2
    @printf("DMRG conserve_qns=%-5s E0 = %.12f  |E - E_ed| = %.1e  variance %.1e  maxlinkdim %d  MPO links %s  (%.1f s)\n",
        conserve_qns, E, abs(E - E_ed), var, maxlinkdim(psi), linkdims(H), t)
    @assert abs(E - E_ed) < 1.0e-10 && abs(var) < 1.0e-10 && all(==(5), linkdims(H))
    results[conserve_qns] = (; sites, H, psi0, E, psi)
end
@assert hasqns(results[true].psi[1]) && !hasqns(results[false].psi[1])

# --- dmrg() rebuilt from its parts (the loop of ITensorMPS src/dmrg.jl without noise, observer and printing)
function my_dmrg(H, psi0; nsweeps, maxdim, cutoff)
    psi = orthogonalize(psi0, 1)                 # centre at site 1: everything to the right is right-isometric
    PH = ProjMPO(H)                              # cached left/right environments L, R
    E = 0.0
    for sw in 1:nsweeps, (b, ha) in sweepnext(length(psi))   # b = 1..N-1 (ha=1), then N-1..1 (ha=2)
        position!(PH, psi, b)                    # extend environments incrementally to bracket sites b, b+1
        phi = psi[b] * psi[b + 1]                # two-site tensor = current guess
        vals, vecs = eigsolve(PH, phi, 1, :SR; ishermitian = true, tol = 1.0e-14, krylovdim = 3, maxiter = 1,
            verbosity = 0)                       # dmrg() passes these defaults: a few Lanczos steps per bond
        E = vals[1]
        replacebond!(PH, psi, b, vecs[1]; maxdim = maxdim[min(sw, end)], cutoff,
            ortho = ha == 1 ? "left" : "right", normalize = true)
    end
    return E, psi
end
(; sites, H, psi0) = results[false]
t_mine = @elapsed E_mine, psi_mine = my_dmrg(H, psi0; nsweeps = 10, maxdim = [10, 20, 40, 64], cutoff = 1.0e-14)
@printf("hand-written sweep loop: E0 = %.12f  |E - dmrg()| = %.1e  (%.1f s)\n", E_mine, abs(E_mine - results[false].E), t_mine)
@assert abs(E_mine - results[false].E) < 1.0e-10

# --- the effective Hamiltonian at the orthogonality centre: applied, never formed
psi = orthogonalize(results[false].psi, 6)
PH = ProjMPO(H)
position!(PH, psi, 6)
phi = psi[6] * psi[7]
e_local = scalar(dag(phi) * PH(phi)) / scalar(dag(phi) * phi)
e_global = inner(psi', H, psi) / inner(psi, psi)
L, R = PH.LR[PH.lpos], PH.LR[PH.rpos]
@printf("centre at bond (6,7): local <phi|H_eff|phi> = %.12f = global <psi|H|psi> = %.12f\n", e_local, e_global)
@printf("H_eff as a matrix would hold %d entries; L, H[6], H[7], R hold %d (L has inds of dims %s)\n",
    dim(phi)^2, dim(L) + dim(H[6]) + dim(H[7]) + dim(R), dim.(inds(L)))
@assert abs(e_local - e_global) < 1.0e-12 && dim(phi)^2 > 50 * (dim(L) + dim(R))
println("OK")
