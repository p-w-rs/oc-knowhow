# env: julia
# expect-contains: OK
# timeout: 400
# Shows: automatic differentiation of ITensor code with Zygote (ITensors 0.9.32 ChainRulesCore extension, ITensorMPS
# 0.4.2 rules). What works exactly: contraction chains (pullback = contract the cotangent with the conjugate of the other
# operand; index matching does the transposes), gradients with respect to ITensors, renaming functions (one generic
# pullback renames indices back), complex tensors. What fails: svd, qr and factorize of an ITensor raise
# `iterate(::Nothing)`: a rule matched by positional types is called with keywords it does not accept, and the keyword
# fallback of rrule returns nothing (svd: ChainRules' generic rrule(svd, ::AbstractMatrix) on the order-2 NDTensors
# Tensor; qr and factorize: ITensors' own rrule(permute), reached through permute(...; allow_alias = true)); eigen raises
# "Not implemented". Workaround for spectral losses: matrix(permute(T, i, j)), then LinearAlgebra. MPS gradients:
# differentiate w.r.t. an MPS and you get an MPS with new link indices; differentiate through MPS(Vector{ITensor}) to get
# per-tensor gradients (checked against central differences).
using ITensors, ITensorMPS, LinearAlgebra, Printf, Random, Zygote
using ITensors.NDTensors: NDTensors
Random.seed!(7)

errline(f) = try
    f(); "no error"
catch e
    first(split(sprint(showerror, e), '\n'))
end

i, j, k = Index(3, "i"), Index(4, "j"), Index(5, "k")
B, C = random_itensor(j, k), random_itensor(i, k)
x = randn(3, 4)

# --- contraction chains: exact
g = Zygote.gradient(x -> scalar(ITensor(x, i, j) * B * C), x)[1]
@assert maximum(abs, g - Array(B * C, i, j)) == 0
A = random_itensor(i, j)
gA = Zygote.gradient(a -> scalar(a * B * C), A)[1]
@assert gA isa ITensor && norm(gA - B * C) == 0                       # the gradient is an ITensor with A's indices
gR = Zygote.gradient(a -> scalar(prime(a, i) * replaceind(C, i => i') * B), A)[1]
@assert norm(gR - B * C) == 0                                          # renamings pull back by renaming
Z = random_itensor(ComplexF64, i, k)
f(x) = real(scalar(dag(Z * ITensor(x, k, j)) * (Z * ITensor(x, k, j))))
xr = randn(5, 4)
gz = Zygote.gradient(f, xr)[1]
zm = Array(Z, i, k)
@assert maximum(abs, gz - 2 * real(zm' * zm) * xr) < 1.0e-12        # complex intermediates, real input
println("contractions, ITensor-valued gradients, renamings, complex: exact")

# --- factorizations
svdloss(x) = (F = svd(ITensor(x, i, j), i); scalar(F.S * dag(F.S)))       # = ||x||^2
function qrloss(x)
    Q, R = qr(ITensor(x, i, j), i)
    return scalar(R * dag(R))
end
function factorizeloss(x)
    L, R = factorize(ITensor(x, i, j), i)
    return scalar(R * dag(R))
end
function eigenloss(y)
    D, U = eigen(ITensor(y + y', i, i'); ishermitian = true)
    return scalar(D * delta(inds(D)...))
end
msgs = Dict(
    "svd" => errline(() -> Zygote.gradient(svdloss, x)),
    "qr" => errline(() -> Zygote.gradient(qrloss, x)),
    "factorize" => errline(() -> Zygote.gradient(factorizeloss, x)),
    "eigen" => errline(() -> Zygote.gradient(eigenloss, randn(3, 3))),
)
for name in ("svd", "qr", "factorize", "eigen")
    println(rpad(name, 10), "-> ", msgs[name])
end
@assert all(occursin("iterate(::Nothing)", msgs[n]) for n in ("svd", "qr", "factorize"))
@assert occursin("Not implemented", msgs["eigen"])

# why svd fails: Zygote finds a ChainRules rule by the positional types alone (an order-2 Tensor is an AbstractMatrix),
# then calls it with ITensor's keywords; the keyword fallback of rrule returns nothing, which Zygote tries to destructure
T = NDTensors.tensor(random_itensor(i, j))
CR = Zygote.ChainRules
rules = methods(CR.rrule, (typeof(svd), typeof(T)))
r = CR.rrule(Zygote.ZygoteRuleConfig(), svd, T; cutoff = nothing, maxdim = nothing)
println("rrule methods matching svd(::DenseTensor{Float64,2}): ", length(rules), "; called with keywords it returns ", r)
@assert T isa AbstractMatrix && length(rules) == 1 && r === nothing

# the same trap catches any rule written without keywords: matrix(T, i, j) calls permute(T, i, j; allow_alias = true),
# and ITensors' rrule(permute, x, a...) takes no keywords
msg_matrix = errline(() -> Zygote.gradient(x -> sum(svdvals(matrix(ITensor(x, i, j), i, j))), x))
println("matrix(T, i, j) inside Zygote -> ", msg_matrix)
@assert occursin("iterate(::Nothing)", msg_matrix)

# workaround for spectral losses: permute without keywords, then leave ITensor-land with matrix(T)
gn = Zygote.gradient(x -> sum(svdvals(matrix(permute(ITensor(x, i, j), i, j)))), x)[1]   # nuclear norm: gradient U*V'
F = svd(x)
@assert maximum(abs, gn - F.U * F.Vt) < 1.0e-12
println("nuclear norm via matrix(permute(T, i, j)) + svdvals: |gradient - U*V'| = ", maximum(abs, gn - F.U * F.Vt))

# --- MPS: whole-MPS gradient vs per-tensor gradient
function heisenberg(N)
    os = OpSum()
    for n in 1:(N - 1)
        os += "Sz", n, "Sz", n + 1
        os += 0.5, "S+", n, "S-", n + 1
        os += 0.5, "S-", n, "S+", n + 1
    end
    return os
end
s = siteinds("S=1/2", 4)
H = MPO(heisenberg(4), s)
ψ = random_mps(s; linkdims = 2)
E(ψ) = inner(ψ', H, ψ)
gψ = Zygote.gradient(E, ψ)[1]
println("gradient w.r.t. the MPS: ", typeof(gψ), " with link dims ", linkdims(gψ), " (ψ has ", linkdims(ψ), ")")
@assert gψ isa MPS && !any(l -> l in linkinds(ψ), linkinds(gψ))     # new links: not a per-tensor gradient
Et(t) = E(MPS([ψ[1], t, ψ[3], ψ[4]]))
gt = Zygote.gradient(Et, ψ[2])[1]
D = random_itensor(inds(ψ[2]))
ε = 1.0e-6
fd = (Et(ψ[2] + ε * D) - Et(ψ[2] - ε * D)) / (2ε)
ad = scalar(gt * D)
@printf("per-tensor gradient through MPS(Vector{ITensor}): AD %.10f, central difference %.10f\n", ad, fd)
@assert abs(ad - fd) < 1.0e-7

# gradients flow through truncated gate application (the pullback runs the same truncating apply)
gate = op("CX", s[1], s[2])
ga = Zygote.gradient(ψ -> inner(ψ, apply([gate], ψ; cutoff = 1.0e-10)), ψ)[1]
@assert ga isa MPS
println("gradient through apply([gate], ψ; cutoff): ", typeof(ga))
println("OK")
