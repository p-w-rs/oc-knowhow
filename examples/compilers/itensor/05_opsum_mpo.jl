# env: julia
# expect-contains: OK
# timeout: 300
# Shows: how ITensorMPS 0.4.2 compiles a symbolic OpSum into an MPO (svdMPO). Read as a finite-state machine scanning
# sites left to right: link state "finished" (first), "nothing placed yet" (last), and in between the in-progress
# channels that SVD compression of each bond's coefficient matrix keeps, so the bond dimension is 2 + rank: Heisenberg
# 5 = 2 + 3, J1-J2 8 = 2 + 6, uniform all-to-all ZZ 3 = 2 + 1, random all-to-all ZZ 2 + min(n, N - n). The MPO is
# exact (equal to the Kronecker-sum matrix). With QN sites the link index carries one block per QN sector, and at this
# tag MPO(os, sites)'s splitblocks keyword has no effect: split the blocks yourself with splitblocks(linkinds, H).
using ITensors, ITensorMPS, LinearAlgebra, Printf, Random, SparseArrays
Random.seed!(5)

function heisenberg(N; J2 = 0.0)
    os = OpSum()
    for j in 1:(N - 1), (r, J) in ((1, 1.0), (2, J2))
        (j + r <= N && J != 0) || continue
        os += J, "Sz", j, "Sz", j + r
        os += J / 2, "S+", j, "S-", j + r
        os += J / 2, "S-", j, "S+", j + r
    end
    return os
end
function zz_all_to_all(J::AbstractMatrix)
    os = OpSum()
    for i in axes(J, 1), j in (i + 1):size(J, 2)
        os += J[i, j], "Sz", i, "Sz", j
    end
    return os
end

# --- the automaton: entries of a bulk MPO tensor W[n] as 2x2 operators between link states
N = 10
sites = siteinds("S=1/2", N)
H = MPO(heisenberg(N), sites)
@assert linkdims(H) == fill(5, N - 1)
n = 5
ll, rl, s = linkind(H, n - 1), linkind(H, n), sites[n]
named = ["Id" => [1.0 0; 0 1], "Sz" => [0.5 0; 0 -0.5], "S+" => [0.0 1; 0 0], "S-" => [0.0 0; 1 0]]
function label(M)
    norm(M) < 1.0e-12 && return "."
    for (name, O) in named
        c = dot(O, M) / dot(O, O)
        norm(M - c * O) < 1.0e-12 && return (c ≈ 1 ? name : @sprintf("%.2g%s", c, name))
    end
    return "mix"
end
entry(a, b) = Array(H[n] * onehot(ll => a) * onehot(rl => b), s', s)
table = [label(entry(a, b)) for a in 1:5, b in 1:5]
println("W[$n] (rows: left link state, columns: right link state; 1 = finished, 5 = nothing placed yet)")
for a in 1:5
    println("   ", join(rpad.(table[a, :], 7)))
end
@assert table[1, 1] == "Id" && table[5, 5] == "Id"                 # stay finished / stay not started
@assert all(table[1, 2:5] .== ".")                                 # nothing leaves the finished state
@assert all(table[2:4, 2:4] .== ".") && table[5, 1] == "."         # nearest neighbour: no long strings, no onsite term
@assert all(table[5, 2:4] .!= ".") && all(table[2:4, 1] .!= ".")   # start a term / finish it

# --- exact: the MPO contracted to a matrix equals the Kronecker-sum Hamiltonian (N = 6, 64 x 64)
function kron_hamiltonian(N, terms)                                # terms: (coef, op1, i, op2, j)
    mats = Dict("Sz" => sparse([0.5 0; 0 -0.5]), "S+" => sparse([0.0 1; 0 0]), "S-" => sparse([0.0 0; 1 0]))
    site_op(o, k) = reduce(kron, [m == k ? mats[o] : sparse(1.0I, 2, 2) for m in 1:N])
    return sum(c * site_op(a, i) * site_op(b, j) for (c, a, i, b, j) in terms)
end
function mpo_matrix(H, sites)
    T = prod(H)                                                   # site 1 is the most significant bit in kron
    return reshape(Array(T, reverse(sites')..., reverse(sites)...), 2^length(sites), 2^length(sites))
end
s6 = siteinds("S=1/2", 6)
Jr = randn(6, 6)
heis_terms = [(c, a, j, b, j + 1) for j in 1:5 for (c, a, b) in ((1.0, "Sz", "Sz"), (0.5, "S+", "S-"), (0.5, "S-", "S+"))]
zz_terms = [(Jr[i, j], "Sz", i, "Sz", j) for i in 1:6 for j in (i + 1):6]
err_heis = maximum(abs, mpo_matrix(MPO(heisenberg(6), s6), s6) - kron_hamiltonian(6, heis_terms))
err_zz = maximum(abs, mpo_matrix(MPO(zz_all_to_all(Jr), s6), s6) - kron_hamiltonian(6, zz_terms))
@printf("MPO vs Kronecker sum (N=6): Heisenberg max error %.1e, random all-to-all ZZ %.1e\n", err_heis, err_zz)
@assert err_heis < 1.0e-12 && err_zz < 1.0e-12

# --- bond dimension = 2 + rank of the coefficient matrix that crosses each bond
N = 8
s8 = siteinds("S=1/2", N)
dims_j1j2 = linkdims(MPO(heisenberg(N; J2 = 0.5), s8))
dims_uniform = linkdims(MPO(zz_all_to_all(ones(N, N)), s8))
dims_random = linkdims(MPO(zz_all_to_all(randn(N, N)), s8))
println("J1-J2 linkdims ", dims_j1j2, "; uniform all-to-all ZZ ", dims_uniform, "; random all-to-all ZZ ", dims_random)
@assert maximum(dims_j1j2) == 8                                   # 2 + 3 operators x 2 distances
@assert all(==(3), dims_uniform)                                  # J[i<=n, j>n] = 1 has rank 1: n channels merge into 1
@assert dims_random == [2 + min(b, N - b) for b in 1:(N - 1)]     # full rank
# without compression an all-to-all sum would need 2 + n states at bond n (one per open term)

# --- QN sites: one block per QN sector on the links; splitblocks has to be called explicitly
q8 = siteinds("S=1/2", N; conserve_qns = true)
os = heisenberg(N; J2 = 0.5)
Hq = MPO(os, q8)
Hq_nosplit = MPO(os, q8; splitblocks = false)
Hq_split = splitblocks(linkinds, Hq)
l4 = linkind(Hq, 4)
nnzb(H) = sum(nnzblocks, H)
println("QN J1-J2: link 4 sectors ", [qn(l4, b) for b in 1:nblocks(l4)], " with block sizes ",
    blockdim.(Ref(l4), 1:nblocks(l4)))
@printf("stored blocks: default %d, splitblocks=false %d, splitblocks(linkinds, H) %d (nonzeros %d)\n",
    nnzb(Hq), nnzb(Hq_nosplit), nnzb(Hq_split), sum(nnz, Hq))
@assert nnzb(Hq) == nnzb(Hq_nosplit) < nnzb(Hq_split) == sum(nnz, Hq)
psi = random_mps(q8, [isodd(k) ? "Up" : "Dn" for k in 1:N]; linkdims = 4)
@assert inner(psi', Hq, psi) ≈ inner(psi', Hq_split, psi)       # same operator, finer blocks
println("OK")
