# env: julia
# expect-contains: OK
# timeout: 300
# Shows: what A * B costs in ITensors.jl 0.9.32. A fixed ~0.5 us per call (untyped ITensor field -> dynamic dispatch,
# pairwise index scan to build NCON labels, allocation) dominates small tensors; dense contraction is TTGT (permute,
# reshape, BLAS gemm), so contracted indices out of order cost extra permutations; A * B * C is a left fold unless you
# pass sequence = "automatic", which only works after `using TensorOperations` (exhaustive optimaltree search).
using ITensors, LinearAlgebra, Printf, Random
Random.seed!(2)

errline(f) = try
    f(); "no error"
catch e
    first(split(sprint(showerror, e), '\n'))
end

function mintime(f; inner = 1, reps = 7)
    f()
    best = Inf
    for _ in 1:reps
        best = min(best, @elapsed(for _ in 1:inner
            f()
        end) / inner)
    end
    return best
end

# --- fixed overhead per binary contraction: C(i,k) = A(i,j) B(j,k), all dims n, vs mul! on the same matrices.
# The two are timed alternately within each repetition, so both see the same machine state (multithreaded BLAS on a
# CPU with performance and efficiency cores varies from moment to moment); each takes its best repetition.
function overhead(n; reps = 9)
    a, b, c = randn(n, n), randn(n, n), zeros(n, n)
    i, j, k = Index(n, "i"), Index(n, "j"), Index(n, "k")
    A, B = ITensor(a, i, j), ITensor(b, j, k)
    @assert Array(A * B, i, k) ≈ a * b
    inner = max(3, round(Int, 2.0e5 / n^3))
    mul!(c, a, b), A * B
    tb = ti = Inf
    for _ in 1:reps
        tb = min(tb, @elapsed(for _ in 1:inner
            mul!(c, a, b)
        end) / inner)
        ti = min(ti, @elapsed(for _ in 1:inner
            A * B
        end) / inner)
    end
    return tb, ti
end
println("    n    mul! ns  ITensor * ns   overhead ns   ratio")
ratios = Dict{Int, Float64}()
for n in (2, 8, 32, 128, 512)
    tb, ti = overhead(n)
    ratios[n] = ti / tb
    @printf("%5d %10.0f %13.0f %13.0f %7.2f\n", n, 1e9tb, 1e9ti, 1e9(ti - tb), ti / tb)
end
@assert ratios[2] > 5 && ratios[512] < 1.5

# --- TTGT: contracted indices in matching order need no permutation; out of order they do
function permutation_cost(n)
    i, j, k, l, m = Index.((n, n, n, n, n))
    A = random_itensor(i, j, k)
    B_aligned = random_itensor(j, k, l, m)    # A = i x (j,k), B = (j,k) x (l,m): reshape and gemm directly
    B_permuted = random_itensor(k, l, j, m)   # j, k neither adjacent nor in A's order: a permutation first
    am, bm, cm = randn(n, n^2), randn(n^2, n^2), zeros(n, n^2)
    @assert inds(A * B_permuted) == (i, l, m)
    inner = max(3, round(Int, 2.0e6 / n^5))
    tg = mintime(() -> mul!(cm, am, bm); inner)
    return tg, mintime(() -> A * B_aligned; inner), mintime(() -> A * B_permuted; inner)
end
tg, ta, tp = permutation_cost(24)
@printf("order-3 x order-4, n=24: bare gemm %.0f us, aligned %.0f us (%.2fx), permuted %.0f us (%.2fx)\n",
    1e6tg, 1e6ta, ta / tg, 1e6tp, tp / tg)
@assert tp > 1.2ta

# --- contraction order: left fold by default; "automatic" needs TensorOperations
n = 1000
i, j, k = Index(n, "i"), Index(n, "j"), Index(n, "k")
M, N, v = random_itensor(i, j), random_itensor(j, k), random_itensor(k)
msg = errline(() -> contract(M, N, v; sequence = "automatic"))
println("sequence = \"automatic\" before `using TensorOperations` -> ", msg)
@assert occursin("Optimal contraction sequence isn't defined", msg)

using TensorOperations   # loads the ITensorsTensorOperationsExt extension (TensorOperations.optimaltree)

seq = ITensors.optimal_contraction_sequence([M, N, v])
cost_left = ITensors.contraction_cost([M, N, v]; sequence = Any[Any[1, 2], 3])
cost_opt = ITensors.contraction_cost([M, N, v]; sequence = seq)
t_left = mintime(() -> M * N * v; reps = 5)
t_auto = mintime(() -> contract(M, N, v; sequence = "automatic"); reps = 5)
@printf("M(i,j) N(j,k) v(k), n=%d: left fold %.2f ms, automatic %.3f ms (%.0fx); sequence %s; costs %s vs %s\n",
    n, 1e3t_left, 1e3t_auto, t_left / t_auto, seq, cost_left, cost_opt)
@assert seq == Any[1, Any[2, 3]] && sum(cost_left) == 1.001e9 && sum(cost_opt) == 2.0e6
@assert M * N * v ≈ contract(M, N, v; sequence = "automatic") ≈ contract([M, N, v]; sequence = Any[1, Any[2, 3]])
@assert t_left > 5t_auto
ITensors.enable_contraction_sequence_optimization()     # a global flag: every multi-tensor * now searches
t_flag = mintime(() -> M * N * v; reps = 5)
ITensors.disable_contraction_sequence_optimization()
@printf("with enable_contraction_sequence_optimization(): M * N * v %.3f ms\n", 1e3t_flag)
@assert t_flag < t_left / 5
println("OK")
