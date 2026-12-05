# env: julia
# project: next
# expect-contains: OK
# timeout: 400
# Shows: the ITensor rewrite (ITensorBase 0.16.10, TensorAlgebra 0.23.17, GradedArrays 0.17.24, MatrixAlgebraKit), which
# lives only in the ITensor registry. An Index is a named unit range whose name (IndexName) is a 128-bit UUID + key=>value
# tags + prime level; an ITensor is a NamedTensor wrapping any array. Element access, + and * align by name; contraction
# maps names to Int labels and calls TensorAlgebra.contract (matricize + mul!, i.e. TTGT). Factorizations are
# MatrixAlgebraKit verbs on a named bipartition; svd_trunc reports the 2-norm of the discarded singular values (not the
# classic relative squared weight). Symmetric tensors: an Index over a graded range ([U1(0) => 2, U1(1) => 3]) gives
# block-structured GradedArrays, and contraction needs a dual pair (conj(x) * y), not two copies of the same axis.
using ITensorBase: ITensorBase, ITensor, Index, IndexName, align, inds, name, noprime, plev, prime, space, tags, unnamed,
    uuid
using TensorAlgebra: TensorAlgebra, isdual
using MatrixAlgebraKit: qr_compact, svd_trunc, svd_vals
using GradedArrays: GradedArrays, U1, dual
using LinearAlgebra, Printf, Random
Random.seed!(8)

errline(f) = try
    f(); "no error"
catch e
    first(split(sprint(showerror, e), '\n'))
end

# --- Index = NamedUnitRange{IndexName}; identity = uuid + tags + prime level
i, j, k = Index(2), Index(3), Index(4)
n = name(i)
@assert n isa IndexName && length(i) == 2 && unnamed(i) === Base.OneTo(2)
@assert i != Index(2) && prime(i) != i && noprime(prime(i)) == i && plev(prime(i)) == 1
t = Index(2; tags = "site" => "1")
@assert tags(t)["site"] == "1"                                   # tags are a sorted key => value dictionary
long = Index(2; tags = ("a_tag_name_longer_than_sixteen_characters" => "x", "b" => "", "c" => "", "d" => "", "e" => ""))
@assert length(tags(long)) == 5                                  # no 4-tag / 16-character limit any more
@printf("sizeof(Index) = %d bytes, isbits %s; uuid has %d bits\n", sizeof(i), isbitstype(typeof(i)), 8 * sizeof(uuid(i)))

# --- named tensors: access, + and * by name, never by position
a = randn(i, j)
@assert a[j[2], i[1]] == unnamed(a)[1, 2]                        # element lookup by name, in any order
c = randn(j, i)
@assert unnamed(a + c) ≈ unnamed(a) + permutedims(unnamed(c))    # + aligns c to a's order
b = randn(j, k)
ab = a * b
@assert Set(inds(ab)) == Set([i, k]) && unnamed(ab) ≈ unnamed(a) * unnamed(b)
println("a(i,j) * b(j,k): result indices are i and k; values = matrix product")

# the label layer costs about as much as in classic ITensors: a fixed overhead per call
function mintime(f; inner = 2000, reps = 7)
    f()
    return minimum(@elapsed(for _ in 1:inner
        f()
    end) / inner for _ in 1:reps)
end
i2, j2, k2 = Index(2), Index(2), Index(2)
a2, b2 = randn(i2, j2), randn(j2, k2)
m1, m2, m3 = randn(2, 2), randn(2, 2), zeros(2, 2)
t_named, t_blas = mintime(() -> a2 * b2), mintime(() -> mul!(m3, m1, m2))
@printf("2x2 named contraction %.0f ns vs mul! %.0f ns (%.0fx)\n", 1e9t_named, 1e9t_blas, t_named / t_blas)
@assert t_named > 5t_blas

# --- the lower layer: TensorAlgebra.contract on labels (any type), the same NCON output order as classic ITensors
A, B = randn(2, 3, 4), randn(4, 3, 5)
C, labels = TensorAlgebra.contract(A, (:a, :b, :c), B, (:c, :b, :d))
@assert labels == [:a, :d] && C ≈ reshape(A, 2, 12) * reshape(permutedims(B, (2, 1, 3)), 12, 5)

# --- factorizations: MatrixAlgebraKit verbs on a named bipartition
i4, j4, k4, l4 = Index.((4, 4, 4, 4))
x = randn(i4, j4, k4, l4)
u, s, v, ϵ = svd_trunc(x, (i4, k4), (j4, l4); trunc = (; maxrank = 5))
vals = sort(svd_vals(x, (i4, k4), (j4, l4)); rev = true)
err = norm(unnamed(x - u * s * v))                              # named subtraction aligns the indices first
@printf("svd_trunc maxrank 5: eps = %.4f = 2-norm of discarded values %.4f = ||x - usv|| %.4f; relative squared %.4f\n",
    ϵ, norm(vals[6:end]), err, (ϵ / norm(vals))^2)
@assert ϵ ≈ norm(vals[6:end]) ≈ err
xmisaligned = norm(unnamed(x) - unnamed(u * s * v))             # positional arrays: (i,j,k,l) vs (i,k,j,l)
@printf("the same difference on unnamed (positional) arrays: %.4f (wrong: dimensions misaligned)\n", xmisaligned)
@assert xmisaligned > 1.5 * err
q, r = qr_compact(a, (i,))                                     # q(i, new), r(new, j): a fresh bond index
bond = only(setdiff(collect(inds(q)), [i]))
@assert length(bond) == 2 && Set(inds(r)) == Set([bond, j])
@assert unnamed(align(q * r, (i, j))) ≈ unnamed(a)               # align = the classic permute, by name

# --- symmetric tensors: graded indices (GradedArrays), duals instead of arrows
gi = Index([U1(0) => 2, U1(1) => 3]; tags = "i")
gj = Index([U1(0) => 1, U1(1) => 2]; tags = "j")
gk = Index([U1(-1) => 1, U1(0) => 2]; tags = "k")
gx = randn(gi, gj)
gy = randn((gj,), (gk,))                                         # map form: gj in the codomain, gk in the domain
println("graded randn(i, j): ", nameof(typeof(unnamed(gx))), " of size ", size(unnamed(gx)))
@assert nameof(typeof(unnamed(gx))) == :GradedArray && !any(isdual, map(space, Tuple(inds(gx))))
gz = conj(gx) * gy                                               # conj dualizes gx's axes: gj meets dual(gj)
@assert length(inds(gz)) == 2
msg = errline(() -> gx * gy)
println("x(i,j) * y(j -> k) with two non-dual copies of j -> ", msg)
@assert occursin("Contracted axes do not match", msg)
println("OK")
