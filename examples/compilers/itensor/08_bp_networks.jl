# env: julia
# expect-contains: OK
# timeout: 400
# Shows: networks on general graphs with ITensorNetworks 0.22.0. A network is any collection of ITensors on named
# vertices (edges inferred from shared indices). Belief propagation (BP) estimates the full contraction from messages:
# Z_BP = prod(vertex scalars) / prod(edge scalars). Checked on the classical Ising partition function (all entries
# positive) against brute force: exact on a tree (default: one forest-cover sweep), approximate on a loopy 4x4 grid
# (maxiter is mandatory there; the error grows towards the critical coupling); a 15-line BP written from scratch on raw
# ITensors gives the same numbers as the library. BP, scalar(alg = "exact") and contraction_sequence need an optional
# backend package (TensorOperations) to choose contraction orders.
using ITensors, ITensorNetworks, LinearAlgebra, Printf, Random
using Graphs: edges, neighbors, nv, ne, vertices, src, dst
using NamedGraphs: NamedEdge, named_comb_tree, named_grid
using ITensorNetworks: logscalar, contraction_sequence
Random.seed!(9)

errline(f) = try
    f(); "no error"
catch e
    first(split(sprint(showerror, e), '\n'))
end

# Ising model Z = sum_s exp(beta sum_<uv> s_u s_v) as a network: W = sqrt(W) sqrt(W) on every edge, and on every
# vertex T[a1..ak] = sum_s prod_k sqrtW[s, a_k] (a copy tensor with the half-edges absorbed)
function ising_network(g, β)
    W = [exp(β) exp(-β); exp(-β) exp(β)]
    F = eigen(Symmetric(W))
    sqrtW = F.vectors * Diagonal(sqrt.(F.values)) * F.vectors'
    link = Dict{Any, Index{Int}}()
    for e in edges(g)
        l = Index(2, "Link")
        link[(src(e), dst(e))] = l
        link[(dst(e), src(e))] = l
    end
    tensors = Dict(v => sum(prod(ITensor(sqrtW[s, :], link[(v, w)]) for w in neighbors(g, v)) for s in 1:2)
        for v in vertices(g))
    return ITensorNetwork(tensors), link
end
function brute_force_logZ(g, β)
    vs = collect(vertices(g))
    pos = Dict(v => n for (n, v) in enumerate(vs))
    es = [(pos[src(e)], pos[dst(e)]) for e in edges(g)]
    Z = 0.0
    for c in 0:(2^length(vs) - 1)
        s = [((c >> (n - 1)) & 1) == 0 ? 1 : -1 for n in 1:length(vs)]
        Z += exp(β * sum(s[a] * s[b] for (a, b) in es))
    end
    return log(Z)
end

# BP from scratch: m[u->v] = normalize(T_u * prod_{w != v} m[w->u]); logZ = sum_v log(T_v * all incoming m)
# - sum_edges log(m[u->v] * m[v->u])
function my_bp_logZ(tn, g, link; iters)
    m = Dict((u, v) => ITensor(fill(1 / sqrt(2), 2), link[(u, v)]) for u in vertices(g) for v in neighbors(g, u))
    for _ in 1:iters
        new = empty(m)
        for (u, v) in keys(m)
            x = tn[u]
            for w in neighbors(g, u)
                w == v || (x *= m[(w, u)])
            end
            new[(u, v)] = x / norm(x)
        end
        m = new
    end
    vertex_term(v) = log(scalar(foldl(*, (m[(w, v)] for w in neighbors(g, v)); init = tn[v])))
    edge_term(e) = log(scalar(m[(src(e), dst(e))] * m[(dst(e), src(e))]))
    return sum(vertex_term, vertices(g)) - sum(edge_term, edges(g))
end

β = 0.3
tree = named_comb_tree((4, 4))                                    # 16 vertices, 15 edges, no loops
grid = named_grid((4, 4))                                         # 16 vertices, 24 edges, 9 loops
tn_tree, link_tree = ising_network(tree, β)
tn_grid, link_grid = ising_network(grid, β)
println("tree: ", nv(tree), " vertices, ", ne(tree), " edges; grid: ", nv(grid), " vertices, ", ne(grid), " edges")
@assert nv(tn_grid) == 16 && ne(tn_grid) == 24                     # edges were inferred from shared indices

msg_backend = errline(() -> contraction_sequence(tn_tree))
println("contraction_sequence without a backend package -> ", msg_backend)
@assert occursin("Try loading a backend package", msg_backend)
msg_bp_backend = errline(() -> logscalar(tn_tree; alg = "bp"))
@assert occursin("Try loading a backend package", msg_bp_backend)  # BP contracts local regions with "optimal" orders

using TensorOperations                                           # loads ITensorNetworksTensorOperationsExt

# --- tree: BP is exact
lz_tree = brute_force_logZ(tree, β)
lz_tree_bp = logscalar(tn_tree; alg = "bp")
lz_tree_exact = log(scalar(tn_tree; alg = "exact"))
@printf("tree, beta=%.2f: log Z brute force %.12f, BP %.12f, exact contraction %.12f\n",
    β, lz_tree, lz_tree_bp, lz_tree_exact)
@assert abs(lz_tree_bp - lz_tree) < 1.0e-10 && abs(lz_tree_exact - lz_tree) < 1.0e-10

# --- loopy grid: maxiter is required; the BP (Bethe) estimate is approximate
msg_maxiter = errline(() -> logscalar(tn_grid; alg = "bp"))
println("BP on a loopy graph without maxiter -> ", msg_maxiter)
@assert occursin("You need to specify a number of iterations for BP!", msg_maxiter)
println("  beta   log Z exact   log Z BP   relative error   from-scratch BP")
errs = Float64[]
for b in (0.1, 0.3, 0.44)
    tn, link = ising_network(grid, b)
    exact = brute_force_logZ(grid, b)
    bp = logscalar(tn; alg = "bp", cache_update_kwargs = (; maxiter = 100, tol = 1.0e-14))
    mine = my_bp_logZ(tn, grid, link; iters = 100)
    push!(errs, abs(bp - exact) / abs(exact))
    @printf("  %.2f  %11.6f  %10.6f  %14.2e  %15.10f\n", b, exact, bp, errs[end], mine)
    @assert abs(mine - bp) < 1.0e-9                               # same algorithm, same fixed point
end
@assert errs[1] < 1.0e-3 && errs[1] < errs[2] < errs[3]           # loops matter more as correlations grow
@assert abs(my_bp_logZ(tn_tree, tree, link_tree; iters = 10) - lz_tree) < 1.0e-10
println("OK")
