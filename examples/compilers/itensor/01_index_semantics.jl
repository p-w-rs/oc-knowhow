# env: julia
# expect-contains: OK
# timeout: 300
# Shows: what an Index is in ITensors.jl 0.9.33 and what its identity buys: == compares id, prime level and tags (not
# the arrow, not the dimension); addition and element access ignore index order; * contracts equal indices and orders the
# result as A's free indices then B's; mismatches raise errors instead of silently misaligning; tags are silently cut to
# 4 tags of 16 characters (which can make intended-distinct indices equal); QN arrows; combiner, delta and EmptyStorage;
# ids come from a task-local RNG that Random.seed! does not touch; a new Index costs ~30 ns (~1 µs up to 0.9.32).
using ITensors, LinearAlgebra, Printf, Random
using ITensors.NDTensors: NDTensors

errline(f) = try
    f(); "no error"
catch e
    first(split(sprint(showerror, e), '\n'))
end

# --- identity: id + plev + tags; dir and space are not compared
i, j, k = Index(2, "i"), Index(3, "j"), Index(4, "k")
@assert i == copy(i) && i != Index(2, "i")              # same dim and tags, new random id -> different index
@assert i != i' && noprime(i'') == i && i != settags(i, "x")
@assert i == dag(i) && hash(i) == hash(dag(i))           # the arrow is not part of identity
same_id_other_dim = Index(id(i), 5, dir(i), tags(i), plev(i))
@assert same_id_other_dim == i && dim(same_id_other_dim) != dim(i)   # nor is the space: renaming code must check dims
s = sim(i)
@assert s != i && dim(s) == dim(i) && tags(s) == tags(i)
@printf("Index{Int}: sizeof %d bytes, isbits %s; i == dag(i): %s\n", sizeof(i), isbitstype(typeof(i)), i == dag(i))
@assert sizeof(i) == 192 && isbitstype(typeof(i))

# --- order never leaks into the interface
A = random_itensor(i, j)
B = random_itensor(j, i)
@assert A[i => 2, j => 3] == A[j => 3, i => 2]
@assert inds(A + B) == inds(A) && Array(A + B, i, j) ≈ Array(A, i, j) + Array(B, i, j)
D, E = random_itensor(k, j), random_itensor(j, i)
@assert inds(D * E) == (k, i)                            # uncontracted of the first operand, then of the second
@assert ndims(random_itensor(i) * random_itensor(k)) == 2 && ndims(A * A) == 0   # outer product / full contraction

# --- errors instead of silent misalignment
C = random_itensor(i, k)
msg_add = errline(() -> A + C)
msg_rep = errline(() -> replaceind(A, i => k))
println("A(i,j) + C(i,k)        -> ", msg_add)
println("replaceind(A, i => k)  -> ", msg_rep)
@assert startswith(msg_add, "You are trying to add an ITensor with indices")
@assert startswith(msg_rep, "Attempting to replace the Indices")

# --- tags: at most 4 tags of at most 16 characters, silently truncated unless strict mode is on
t20 = Index(2, "abcdefghijklmnopqrst")
t5 = Index(2, "a,b,c,d,e")
println("20-character tag kept as ", tags(t20), "; 5 tags kept as ", tags(t5))
@assert tags(t20) == TagSet("abcdefghijklmnop") && length(tags(t5)) == 4
x = settags(i, "site_number_0001_x")
y = settags(i, "site_number_0001_y")
@assert x == y                                           # both truncated to "site_number_0001": now the same index
ITensors.set_strict_tags!(true)
msg_strict = errline(() -> Index(2, "abcdefghijklmnopqrst"))
ITensors.set_strict_tags!(false)
@assert occursin("maximum number of allowed tags (4)", msg_strict) && occursin("longest allowed tag (16)", msg_strict)

# --- QN indices: arrows must be opposite to contract; dag flips them
q = Index([QN("Sz", 1) => 1, QN("Sz", -1) => 1], "q")
@assert dir(q) == ITensors.Out && dir(dag(q)) == ITensors.In && q == dag(q)
Q1 = random_itensor(QN("Sz", 0), q, dag(q'))
msg_arrow = errline(() -> random_itensor(QN("Sz", 0), q, q') * random_itensor(QN("Sz", 0), q', dag(q'')))
println("QN contraction with equal arrows -> ", msg_arrow)
@assert startswith(msg_arrow, "Attempting to contract IndexSet")
@assert ndims(Q1 * random_itensor(QN("Sz", 0), q', dag(q''))) == 2
@assert flux(Q1) == QN("Sz", 0) && nnzblocks(Q1) == 2   # only flux-conserving blocks are stored

# --- special storage: combiner (no data), delta (one stored value), EmptyStorage (allocated on first write)
T = random_itensor(i, j, k)
Cmb = combiner(i, k; tags = "c")
c = combinedind(Cmb)
@assert dim(c) == 8 && storage(Cmb) isa NDTensors.Combiner && dag(Cmb) * (Cmb * T) ≈ T
l = Index(2, "l")
@assert storage(delta(i, l)) isa NDTensors.Diag{Float64, Float64}
@assert A * delta(i, l) ≈ replaceind(A, i => l)
@assert storage(ITensor(i, j)) isa NDTensors.EmptyStorage && ITensor() + A ≈ A

# --- where ids come from: a task-local Xoshiro, seeded from system entropy; Random.seed! does not reach it
Random.seed!(42); id1 = id(Index(2))
Random.seed!(42); id2 = id(Index(2))
@assert id1 != id2
Random.seed!(ITensors.index_id_rng(), 42); id3 = id(Index(2))
Random.seed!(ITensors.index_id_rng(), 42); id4 = id(Index(2))
@assert id3 == id4                                      # seeding the id RNG itself makes ids reproducible
println("Random.seed!(42) twice -> ids equal: ", id1 == id2, "; seeding ITensors.index_id_rng() twice -> ", id3 == id4)

# --- cost of a new Index: since 0.9.33 index_id_rng() is get!(Xoshiro, task_local_storage(), key) and builds its Xoshiro
# once per task; 0.9.32 wrote get!(task_local_storage(), key, Xoshiro()), a fresh Xoshiro() (~1 µs) on every call
function per_call(f, n)
    f()
    return @elapsed(for _ in 1:n
        f()
    end) / n
end
t_index = per_call(() -> Index(2), 20_000)
t_idrng = per_call(() -> ITensors.index_id_rng(), 20_000)
t_xoshiro = per_call(() -> Xoshiro(), 20_000)
t_rand = let rng = ITensors.index_id_rng()
    per_call(() -> rand(rng, UInt64), 200_000)
end
@printf("Index(2) %.0f ns; index_id_rng() %.0f ns; Xoshiro() %.0f ns; rand(rng, UInt64) %.1f ns\n",
    1e9t_index, 1e9t_idrng, 1e9t_xoshiro, 1e9t_rand)
@assert t_idrng < 0.1t_xoshiro && t_index < 0.2t_xoshiro  # the RNG is reused now
println("OK")
