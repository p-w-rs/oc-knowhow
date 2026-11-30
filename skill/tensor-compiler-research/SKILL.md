---
name: tensor-compiler-research
description: Research frontier of tensor compilers (2023–2026) for anyone building a better one — twelve papers read for what they do, why it works and what a from-scratch successor should take: tile-level IRs and layout algebras (CuTe and Graphene shape:stride tuples, threads as tensors, specs decomposed to atomic specs; Tilus local/spatial Kronecker layouts and free dtype views; TVM TIRx TileLayout axes; Ladder typed tiles; TileLang), low-bit and microscaled types (storage vs compute type, sub-byte packing, offline weight re-layout, LCM-aligned access tiles), fusion past dependences (Neptune's break-and-repair reduction fusion with derived repair functions, rolling and split-K updates = FlashAttention and FlashDecoding, online norms), equality saturation (Trinity's tile-level e-graphs with expression propagation, effect guards and two-pass extraction; HARDBOILED's egglog instruction selection), fusion through distributed shared memory (FlashFuser's dsm collectives and minimax memory-level cost model), memory-driven fission (MAGIS dimension graphs), linear operators in disguise on tensor cores (Toeplitz convolution, resampling, DCT), sparse convolution as dense GEMM with sparse iterators (TorchSparse++), tile-level compute–communication overlap (TileLink notify/wait with acquire/release), CUDA graphs with parameter indirection and selective capture (GraCE), accelerator design languages with composable typed schedules (Allo), a coverage matrix against TVM 0.27, tinygrad, XLA and IREE 3.14, how they search, tensor-network workloads, open problems and how to read such papers, with tested NumPy models of the core ideas. Load before designing a new tensor compiler, IR or scheduling language, judging or reproducing a compiler paper, or explaining why FlashAttention-style fusion, layout algebras, low-bit kernels, sparse kernels, overlap or CUDA graphs are hard for today's compilers.
---

# Tensor-compiler research (2023–2026): the ideas a successor should take

Twelve recent papers attack what TVM, tinygrad, XLA and IREE still do badly, read here for the *what* and the *why* so
the ideas can be reused or rebuilt: per paper the problem, idea, mechanism, evidence with caveats, code, and where the
idea already lives in the pinned systems (TVM 0.27.0.post1, tinygrad `20b7190`, XLA `97b8433`, IREE 3.14.0; see
**tensor-compilers**). "(verified)" = checked by the NumPy examples (macOS arm64, Linux x86-64 and aarch64), or read
in the pinned source trees.
"p.N" = PDF page of the published version (arXiv for HARDBOILED and FlashFuser); the arXiv copies of TorchSparse++,
Allo, Tilus, Neptune and TileLink may paginate differently. Library ids: `arxiv-2512-02371` (HARDBOILED),
`arxiv-2512-12949` (FlashFuser), `graphene-asplos23`, `arxiv-2311-12862` (TorchSparse++), `magis-asplos24`,
`arxiv-2404-04815` (Allo), `arxiv-2504-12984` (Tilus), `trinity-asplos26`, `arxiv-2510-08726` (Neptune),
`arxiv-2503-20313` (TileLink), `ladder-osdi24`, `grace-osdi26`; background `halide-pldi13`, `arxiv-2207-04296`,
`arxiv-2205-13603`, `arxiv-2311-02103`, `arxiv-2002-11054`; sources `tvm-source`, `tinygrad-source`, `xla-source`,
`iree-source`. Related: **tvm-tirx**, **xla**, **iree**, **tinygrad-backends**, **gpu-kernels**, **tensor-networks**.

## The four walls

All twelve attack one of four walls. **Representation**: tensor instructions demand exact data-to-thread layouts
(Graphene, Tilus, Ladder). **Fusion**: dependences and on-chip capacity stop it (Neptune, Trinity, FlashFuser; MAGIS is
the dual, fission). **Boundaries**: the work does not stop at the kernel (communication: TileLink; launches: GraCE; the
hardware itself: Allo). **Patterns**: tensor units serve only the patterns libraries anticipated (HARDBOILED,
TorchSparse++, Tilus's odd bit widths). The recurring answer: make the hidden thing (layouts, memory placement,
dependences, signals, launch parameters) an explicit, algebraic, rewritable object of the IR, then search it with a
cheap model plus a little measurement.

| Paper | Venue | Theme | Id | Code, status (Nov 2026) |
|---|---|---|---|---|
| HARDBOILED | CGO 2026 | tensor units beyond matmul; e-graph instruction selection in Halide | `arxiv-2512-02371` | artifact repo only (`cgo2026-hardboiled-artifact`) |
| FlashFuser | HPCA 2026 | GEMM-chain fusion through Hopper distributed shared memory | `arxiv-2512-12949` | no code released |
| Graphene | ASPLOS 2023 | IR with CuTe layouts for data and threads; specs → atomic specs | `graphene-asplos23` (DOI only) | no public release found; the ideas live on in CuTe (CUTLASS 3+), Tilus, TIRx |
| TorchSparse++ | MICRO 2023 | sparse convolution = dense GEMM + sparse iterators | `arxiv-2311-12862` | `mit-han-lab/torchsparse` (MIT), quiet since Feb 2025 |
| MAGIS | ASPLOS 2024 | memory: fission + remat/swap as graph rewrites | `magis-asplos24` | `pku-liang/MAGIS` (MIT), prototype, last push May 2024 |
| Allo | PLDI 2024 | composable typed schedules for spatial accelerators | `arxiv-2404-04815` | `cornell-zhang/allo` (Apache-2.0), maintained |
| Tilus | ASPLOS 2026 | register-layout algebra; any 1–8-bit type | `arxiv-2504-12984` | `NVIDIA/tilus` (Apache-2.0), maintained; has since added wgmma, tcgen05, TMA |
| Trinity | ASPLOS 2026 | equality saturation on a stateful tile IR | `trinity-asplos26` | `kaist-ina/Trinity-AE` (no licence file), research artifact |
| Neptune | PLDI 2026 | reduction fusion with derived repair terms | `arxiv-2510-08726` | `uiuc-arc/neptune` (Apache-2.0); successor Nautilus targets Hopper/Blackwell |
| TileLink | MLSys 2025 | tile-level compute–communication overlap | `arxiv-2503-20313` | continued inside the Triton-distributed project (MIT), active |
| Ladder | OSDI 2024 | types as tiles; storage vs compute type | `ladder-osdi24` | BitBLAS archived (Aug 2025); the work continued in TileLang |
| GraCE | OSDI 2026 | CUDA graphs: graphability rewrites, parameter indirection, selective use | `grace-osdi26` | artifact forks of PyTorch and Triton (no licence file); not merged upstream as far as known |

## Core principles

1. **Name the hidden map.** Tensor instructions are collective: a warp, warpgroup or CTA pair holds operand fragments in
   a hardware-prescribed scatter. Without a name for (thread, slot, address) ↔ logical coordinate, a compiler reaches
   them only through libraries; with a layout algebra, "can this tile feed that instruction?" is an algebraic check.
2. **Legality is negotiable when a compensation exists**: a reduction blocks fusion only if consumers need its final
   value; repair terms, distributivity and factoring restore it afterwards (Neptune, Trinity).
3. **Capacity is the other fusion wall**: give every level (registers, SMEM, DSM, TMEM, L2, HBM, peers) a capacity and a
   size-dependent bandwidth, and fusion, fission and spilling become one decision (FlashFuser, MAGIS, Trinity).
4. **Keep the dense microkernel, push irregularity to the edges** (sparse iterators, offline re-layout, Toeplitz
   tiles), and **lift instead of pattern-matching**: equality saturation removes phase ordering (HARDBOILED, Trinity).
5. **Synchronize below the operator** (per-tile acquire/release signals: TileLink, FlashFuser), treat the **runtime as
   part of the compiler** (GraCE), make **schedules compose and check** (Allo), and **prune analytically, then
   measure end to end** (all of them).

## Representation: tile-level IRs and layout algebras

**Graphene** (`graphene-asplos23`, ASPLOS 2023). *Problem*: CUDA C++ thinks in flat buffers while `ldmatrix` and `mma`
prescribe exact data-to-thread maps; IRs call libraries, expose instructions without the mapping (TVM tensorize, MLIR's
gpu dialect) or hide it in passes (Triton); replacing `ldmatrix` by plain moves costs up to 17% of GEMM speed (p.2).
*Idea*: a tensor is `name : [dims : strides] . elemtype . memory` with **recursive integer tuples**, so a dimension can
have several strides and a tile is a nested tensor, on CuTe's shape algebra (p.3–5); tile sizes are tensors too
(`[2:2]` = every other row; p.5). **Threads are tensors**: a warp `[32].thread` tiled by `[(4,2):(1,16)]` gives Volta's
quad-pairs with generated index code (p.5–6; example 02 rederives it with CuTe's logical divide). **Specs**
`out = Spec(#blocks, #threads)(inputs) { decomposition }` decompose until each leaf matches an **atomic spec** bound to
one instruction: a 32-thread Move of `[1,8].fp16.SH` into `[2,2].[1,2].fp16.RF` is `ldmatrix.x4` (p.6–8); code
generation prints the decomposition. *Evidence* (V100, RTX A6000): GEMM equal to cuBLAS given cuBLAS's tile sizes,
fused MLPs up to 2.39× cuBLASLt while intermediates fit in shared memory, FMHA slightly faster than NVIDIA's MLPerf BERT
kernels (p.9–11). *Caveats*: pre-Hopper; hand-written decompositions, no search. *Lesson*: solve representation before
search; one algebra for data and threads; a new instruction is just a new atomic spec.

**Tilus** (`arxiv-2504-12984`, ASPLOS 2026). *Problem*: 5–7-bit weights keep accuracy better than 4-bit but have no
kernels; Triton has no sub-byte types and converts unpacked layouts through shared memory; Ladder packs only
power-of-two widths and cannot pipeline loads (p.2–3). *Idea*: a thread-block-level VM ("SIMB") with explicit global,
shared and register tensors, and an algebra of **distributed layouts** `f(t, i)` = logical index of slot i of thread t
(p.4–6): `local(n…)` (all in one thread) and `spatial(n…)` (one per thread) combine by a Kronecker product
`h(t,i) = f(t/T_g, i/N_g) ⊙ S_g + g(t%T_g, i%N_g)`, associative, not commutative, with a division; the `mma.m16n8k8`
A operand is `local(2,1).spatial(8,4).local(1,2)` = `(t/4 + 8·(i/2), 2·(t%4) + i%2)`; a (shape, mode_shape,
spatial_modes, local_modes) form is closed under the product (p.6–7). **Free reinterpretation**: `View` changes dtype
and layout at no cost when thread count and bits per thread match — 32 threads × 24 bits is `u8 local(3).spatial(32)`
and `i6 local(2,1).column_spatial(4,8).local(2,1)` (p.5); weights are re-laid out offline to `u8[K/BK, N/BN,
BK·BN·b/8]`, so any width loads as coalesced, pipelinable bytes, cast in registers with `PRMT`/`LOP3` (p.9). Types:
int2–8, uint1–8, float3–8 with any exponent/mantissa split (p.4). *Evidence* (L40S; also A100, H100): 1.75× Triton,
2.61× Ladder, 1.03× Marlin (p.1–2); one template, ~200 configurations, about a minute of tuning (p.12). *Caveats*:
decode-shaped matmuls only; the paper's instructions include `cp.async` but no TMA, wgmma or tcgen05 (p.8); an early
BitBLAS as the Ladder baseline (p.10). *Lesson*: explicit register layouts turn a dtype change into a no-op view and
sub-byte loads into byte loads (example 02 packs an int6 tile and recovers it through exactly this view).

**Ladder** (`ladder-osdi24`, OSDI 2024). *Problem*: custom types (FP8, MXFP, NF4, INT4/2/1, group-scaled) outrun the
hardware's instructions, and narrow elements do not match 4-byte banks and coarse transactions (p.2–4). *Idea*: separate
the **storage type** from the **compute type** (p.3); a `tType` = tile shape + bits + metadata (scales, code books) +
conversion functions (MXFP8 = 32 8-bit values sharing a scale; p.6). The hardware is a stack of levels, each described
by the tile it wants (A100: mma [16,16]@FP16, ldmatrix [16,2]@16B, shared [32]@4B, global [32]@1B; p.7); `slice`,
`map`, `pad`, `convert` align operand tiles with every level; the policy picks the bit-nearest supported compute type
(NF4 → FP16 tensor cores), uses LCMs of the levels' granularities as hints and profiles the survivors (p.7–9); odd
widths are stored at 4-byte granularity, ten 3-bit values per word (p.10). *Evidence* (A100, V100, RTX A6000, MI250):
W4A16 2.3× vLLM, W1A8 up to 14.6× Welder on one decoder layer (p.11–12). *Caveats*: 1-bit gains are against FP16;
per-layer proxies; no software pipelining. *Status*: superseded in practice by TileLang. *Lesson*: a type is a tile
with metadata and conversions; describe each level by the access tile it wants; convert where the bottleneck is.

| | Layout is | Operations | Threads | Exposed |
|---|---|---|---|---|
| CuTe / Graphene | hierarchical shape:stride tuples; tiles are nested shapes | composition, complement, logical divide, product; specs → atomic specs | threads are tensors | yes |
| Tilus | (thread, slot) → logical index | local, spatial, Kronecker product, division, free View | spatial modes | yes, per instruction |
| Ladder | typed tile + per-level access tiles | slice, map, pad, convert; LCM alignment | implicit | no, chosen by policy |
| TVM TIRx (pinned) | iterators (extent, stride, axis) over thread, cluster, memory and TMEM axes | tile, direct_sum, slice, group, canonicalize, swizzle `ComposeLayout`, pack/unpack, `storage()` | in the same layout | yes, hand-written kernels |
| Triton | internal distributed layouts | compiler passes | hidden | no (Tilus's reason not to build on it) |

In the pinned set TIRx is the full algebra (verified, `python/tvm/tirx/layout.py`): `TileLayout` ("A memory layout that
tiles data across devices") binds each iterator to an axis — blocks `bx by bz`, cluster ranks `cbx cby cbz`, threads
`tx warpid laneid wgid tid_in_wg wid_in_wg`, memory `m` (plus Trainium's `P F Bank`), tensor memory `TCol TLane`;
`storage()` drops thread axes, `pack`/`unpack` handle sub-element packing, swizzles are a `ComposeLayout`, and the
tcgen05 datapath layouts encode the lane scatter of `tcgen05.mma` (**tvm-tirx**). XLA keeps minor-to-major layouts in
HLO and leaves register layouts to Triton and its emitters; IREE writes intrinsic layouts as `#iree_gpu.mma_layout`
attributes and encodings; tinygrad has no layout objects. Nobody *searches* layouts with an algebra yet.

## Fusion past dependence and capacity

| Wall | Paper | Mechanism |
|---|---|---|
| dependence | Neptune | fuse anyway, repair with h derived from (f, g) |
| dependence + operator boundaries | Trinity | e-graph over a tile IR; distributivity and factoring remove loop-carried dependences |
| capacity of one SM | FlashFuser | DSM as a memory level; intra-cluster collectives |
| peak memory (the dual) | MAGIS | fission along graph-level dimensions |

**Neptune** (`arxiv-2510-08726`, PLDI 2026). *Problem*: tile languages leave fusion to the programmer, and schedule
compilers refuse to fuse reductions with loop-carried dependences (TVM's legality check forbids it; p.2, p.18), so every
attention variant needs a FlashAttention, FlashDecoding or FlexAttention template. *Idea — break, then repair*: fuse
anyway, then add an algebraic repair term so the final value is right (p.4–5). For a consumer reduction
`X = X f g(r, c)` (reducer f, producer reduction value r, other inputs c), a repair `h(t, r, r')` must satisfy Eq. 3
`h(g(r,c), r, r') = g(r', c)` and Eq. 4 `h(x f y, r, r') = h(x,r,r') f h(y,r,r')`; if g is invertible in c, Eq. 5
builds it: `h(t, r, r') = g(r', g_c⁻¹(r, t))` (p.7–8), solved with SymPy, Eq. 4 checked symbolically. Attention: f = +,
g = exp(c − r), h = t·exp(r − r') (p.8; p.13 prints r' − r, a sign slip that violates Eq. 3 — example 01; the arXiv
version's appendix repeats it in Performer's h₁ and h₂ on p.29, while its h₃ is right). **Rolling
update** keeps the producer's previous and current values and repairs every step → FlashAttention for prefill;
**split-K update** privatizes both reductions into parallel partials and repairs in the global combine,
`sum_g += exp(max_l − max_g)·sum_l` → FlashDecoding (p.8–12). The same rule gives the overflow-safe one-pass L2 norm
(g = (c/r)², h = t·r²/r'²), RMSNorm fused with a per-row max for dynamic quantization (f = max,
h = t·√(r+ε)/√(r'+ε), which distributes over max because the factor is positive) and Performer in 2 kernels instead of
17 (p.13, p.21). It fails on Welford's mean/variance (p.10–11): for g = (c − r)² Eq. 5 gives an h that breaks Eq. 4; a
repair appears once the count joins the state (example 01). Proved over the reals; floating point checked empirically,
RMS error ≤ FlashAttention's and FlexAttention's on prefill (p.10, p.20). Built on TVM TensorIR/TE schedules, Triton
and MetaSchedule, ~10K LOC (p.16). *Evidence* (A100, MI300, RTX A5000, RTX 6000 Ada; 320 setups): best or equal among
compilers in 284, geomean 1.35× the next best (p.17); against hand libraries only 101 of 256 wins, geomean 1.07×, losing
popular cases such as causal prefill on A100 (0.81×; p.19). *Caveats*: no Hopper/Blackwell (left to Nautilus), batch 1,
a ~28-line user schedule (p.18). *Pinned*: IREE hard-codes one instance, `online_attention` (verified; **iree**).

**Trinity** (`trinity-asplos26`, ASPLOS 2026). *Problem*: graph rewriters (TASO, TENSAT) and operator schedulers
(Ansor, TensorIR) meet only at operator boundaries, so FlashAttention-like cross-operator tile optimizations are out of
reach; Mirage enumerates exhaustively and must cut programs into ≤ 5 kernels (p.1–3, p.13). *Idea*: one tile-level IR
where algebra, memory I/O and orchestration are all rewritable — tensors (`input`/`output` in global memory, `variable`
on or off chip), tile index expressions, `load`/`store`, element-wise ops, `rsum`, `matmul`, `seq`, `loop` (p.4); rules
for loop fusion/fission, loop-invariant code motion and its inverse **loop insertion** (redundant compute that enables
fusion), factoring that removes loop-carried dependences, plus 31 TASO/TENSAT rules (p.5, p.17–19). Saturating a
*stateful* IR takes three techniques (p.5–6): **expression propagation** (a load from a just-stored tile becomes the
stored expression), **sequence canonicalization** (right-associative `seq` + two commutation rules) and **semantic
guards** (e-class analyses of read/write regions, aliasing, loop variables and shapes; no fusion across RAW/WAW
hazards). **Two-pass extraction**, because cost depends on context (an add costs one op in a parallel loop, n in a
sequential one): top-k loop structures by kernel count, then bodies greedily by FLOPs per compute unit (p.6–7). Kernels
are cut at outermost parallel loops; a tile goes off chip only if stored and loaded in different loops; tile sizes stay
symbolic until Triton autotuning; ≤ 512 candidates are profiled (p.7–8). Case study: distributivity and factoring
move the division by the running sum out of the key loop, the loops fuse into a FlashAttention-like kernel, and the QKV
projection fuses in by re-indexing its 32 tiles onto the 32 heads — 1.35× FlashInfer on H100 (p.8–9). *Caveat*: that
IR computes `exp(Q·Kᵀ)` with no running max (p.8, Fig. 4) — equal in exact arithmetic, but it overflows (example 01:
256 of 1024 outputs NaN in float32 at logit 104); Neptune's rule is general and safe but needs a template, Trinity's
search is automatic but its rules are fixed. *Evidence*: decode-like blocks (16 tokens over a 1008-token prefix) of six
Transformer variants: 1.10–1.71× TensorRT on H100, up to 3.07× Mirage; 10¹²–10²¹ programs in 203–1459 s, extraction
dominating (p.9–12); winners differ per GPU (spill to HBM on H100, stay on chip on RTX 4090; p.11). Main results
without CUDA graphs; no TMA or warp specialization; attention + FFN together is still too large (p.13, p.21).

**FlashFuser** (`arxiv-2512-12949`, HPCA 2026). *Problem*: H100 raised FP16 compute 3.3× over A100 but HBM bandwidth
only 1.5×, and FFNs take 41–61% of inference time at sequence 512 (p.1); GEMM-chain fusers (Chimera, BOLT, Welder) give
up when the intermediate exceeds one SM's 227 KB (p.3). *Idea*: **distributed shared memory** — the SM-to-SM network of
a thread-block cluster — is a memory level with its own capacity and a bandwidth that falls as clusters grow (p.2–3).
`dsm_all_exchange` (intra-cluster all-reduce of K-split partials), `dsm_shuffle` (ring exchange of C slices),
`dsm_reduce_scatter` and `inter_cluster_reduce` (TMA `cp.reduce.async.bulk`); the cluster shape fixes the dataflow,
`cls_shuffle = cls_l/cls_k`, `cls_reduce = cls_n·cls_k/cls_l` (p.4). An analyzer spills each reused tensor registers
→ SMEM → DSM → global; cost `C_l = V_l/B_l`, minimize `max_l C_l` subject to `U_l ≤ Cap_l` (p.7, Eq. 1–3); five
pruning rules cut ~2.75·10¹³ candidates to ~1.15·10⁶ and the top 11 are profiled (p.7–10). CUTLASS kernels with TMA +
mbarrier many-to-many sync instead of all-to-one cluster syncs (p.8). *Evidence* (H100 SXM): GEMM chains 3.1× PyTorch
with `torch.compile`, 2.4× TensorRT; 2.4× less global traffic; end to end 1.24× (p.9–11). *Caveats*: M fixed at 128
(decode-like); old baselines (TVM 0.9, TASO); H100 only. *Pinned*: TIRx has the pieces but no search — cluster axes, a
`copy_async` "dsmem (shared::cta -> shared::cluster)" variant, TMA `.multicast::cluster`, cluster-scope mbarriers
(verified; **tvm-tirx**); XLA's Triton GEMM configs carry `num_ctas` for one GEMM; nobody fuses GEMM chains via DSM.

**MAGIS** (`magis-asplos24`, ASPLOS 2024). *Problem*: graph scheduling (rematerialization, swapping, reordering) changes
lifetimes, never shapes, and costs latency; TASO-style graph transformation optimizes latency, never memory (p.2). The
dual of fusion, **fission** — split a subgraph along a dimension and run the parts in sequence — cuts peak memory
(p.2, p.4). *Idea*: `M_peak = max_i Σ_{u∈A_i} |u|` over a topological order, hot-spots = tensors live at the peak
(p.3); a **dimension graph** links output and reduce dimensions of producers and consumers, and its connected
components are the graph-level dimensions (batch, head, sequence) along which a subgraph can split (p.5); a fission
`(S, D, n)` slices inputs that carry D and concatenates outputs, or *reduces* them when D is a reduce axis (weight
gradients over micro-batches); candidates are scored on the dominator tree by `(1 − 1/n)·heat(v) − Σ inputs outside H`
(p.5–6). Remat and swapping become graph rewrites, so the scheduler only reorders, incrementally between "narrow-waist"
nodes (4–30× faster; p.7–8, p.13). *Evidence* (RTX 3090 training): at ≤ 10% latency overhead, peak memory 15–60% of
PyTorch's and 15–70% of XLA's (p.10). *Caveats*: without a memory limit it is slower than XLA, TVM and Inductor (unfused
PyTorch calls; p.11); single GPU; dated prototype. *Pinned*: XLA rematerializes greedily (recompute, compress); TVM,
tinygrad and IREE plan memory for a fixed graph; nobody fissions for memory.

## Tensor units for patterns the libraries did not anticipate

**HARDBOILED** (`arxiv-2512-02371`, CGO 2026). *Problem*: tensor cores and AMX are reached through libraries whose
narrow interfaces block fusion, layouts and scheduling; Halide's AMX support took seven months, matched one syntactic
form and assumed operands in VNNI layout; the root cause is phase ordering — Halide's simplifier un-nests ramps and
turns load-of-broadcast into broadcast-of-load, hiding the matmul (p.1–5). *Idea*: a tensor instruction is a vector
instruction with more than one dimension; vectorizing several loops yields nested `Ramp`/`Broadcast` indices and
`vector_reduce_add`, so a matmul is `C + vector_reduce_add(cast(A[..]) * cast(B[..]))` (p.3–4). An egglog
equality-saturation pass selects instructions with four rule classes (p.5, p.14–16): *axiomatic* (undo syntactic
variation; associativity deliberately left out to avoid blow-up), *application-specific* Datalog relations such as
`amx-B-tile(B, loaded)` (standard layout → shuffle + `tile_load`, VNNI verbatim), *lowering* (`C + Σ A·B` with both
relations → `tile_matmul`), *supporting* (types, shapes); extraction by AST size, because the user's schedule
(`store_in(AMXTile)`, `WMMAAccumulator`) already fixes the target (p.6). **Beyond matmul**: a single-channel 1-D
convolution is (h overlapped input rows) × the Toeplitz `A_K(y, x) = K(y − x)` for `0 ≤ y − x < l`, where im2col would
give a matrix-vector product (p.7); downsampling uses `K(y − 2x)`, upsampling a multiphase filter with the phases stored
innermost (p.9). *Evidence*: A100 GEMM 3.36× Halide's CUDA-core schedule but ~1.5× slower than cuBLASLt; a conv layer
1.6× faster than cuDNN at 16 channels, 1.8× slower at 32 (p.6–7); RTX 4070 SUPER against the authors' CUDA-core
schedules: conv1d 2.3× at 256 taps, downsampling 4.6–6.1×, Lanczos resizing 1.47× at 10% tensor-core utilization, a
recursive filter 67.5 → 58 µs at 8% (from lower L1 pressure, not FLOPs), DCT denoising 277 → 68 µs, ~10% faster than
the fast DCT despite 3.6× more FLOPs (p.8–10). *Caveats*: AMX checked only in an emulator; the authors' own baselines;
global reformulations (block-sparse banded resampling) done by hand (p.6, p.9). *Pinned*: tinygrad's tensor-core opt
needs `REDUCE(ADD)` over a `MUL` whose operands each own a range the other lacks (`codegen/opt/postrange.py`), so a
single-channel convolution gets none (verified; example 04 models the rule); TVM tensorizes registered intrinsics,
TIRx has an explicit `Gemm`, XLA maps dots and convolutions; none lifts Toeplitz forms.

**TorchSparse++** (`arxiv-2311-12862`, MICRO 2023). *Problem*: LiDAR point clouds are up to 99.99% sparse; sparse
convolution `x_out_k = Σ_δ Σ_j 1[p_j = s·q_k + δ] (x_in_j · W_δ)` (p.3, Eq. 1) has three GPU dataflows —
gather-GEMM-scatter (library GEMMs, no overlap of memory and compute), fetch-on-demand (fused, no redundant MACs but
4–10× the write-back and atomics) and implicit GEMM (output-stationary; warps in lockstep waste MACs; SpConv v2 sorts
rows by neighbour bitmask) — and SpConv v2's metaprogrammer re-implements CUTLASS in > 40k lines (p.3–4). *Idea*: every
dataflow is a **dense GEMM with sparse global-memory iterators** (p.5, Table 1): implicit GEMM's A loads go through
one indirection, `M[n, k]` = index of output n's k-th neighbour or −1; a kernel is constant code + a small sparse-load
template (parameterized only by tile sizes) + an MMA subroutine generated per tile size by TVM TensorIR, 5% of SpConv's
generator (p.5, p.12); tuning tile sizes alone exceeds cuBLAS's utilization on equal-size dense GEMMs (p.5). Dynamic
shapes without recompiling: hoist div/mod address math out of the inner loop (up to 1.7×) and pad the map to the CTA
tile instead of bounds checks (1.14–1.35×; p.6, p.11). The autotuner adds unsorted implicit GEMM, mask splits and
fetch-on-demand, and tunes per *group of layers sharing a map*, greedily on end-to-end latency, in < 2 min (p.6–7).
*Key finding*: MACs, DRAM bytes and even total kernel time mispredict end-to-end time, because mapping work (bitmasks,
sorting) can be half of it; unsorted implicit GEMM can win end to end although sorted kernels are faster (p.9–12).
*Evidence*: A100/RTX 3090 inference 2.9–3.7× MinkowskiEngine, 1.4–1.7× SpConv 2.3.5; training 1.2–1.3× (p.8).
*Caveats*: batch size 1; one baseline is the authors' earlier library. *Pinned*: no sparse tensors in any of the four
(TVM 0.27 has no SparseTIR buffers; verified); XLA can express only gather + dot + scatter, the unoverlapped dataflow.

## Beyond the kernel: communication, launches, hardware

**TileLink** (`arxiv-2503-20313`, MLSys 2025). *Problem*: communication costs 10–50% of execution even with fast links;
decomposed operators (Async-TP) leave small GEMMs under-using the GPU and sync through the host, fused kernels (FLUX)
need ~2000 lines of CUDA, and compilers lack a memory model for cross-device signals (`ld.global.acquire`,
`red.release`) (p.1–5). *Idea*: decouple communication and compute design spaces — tile size, tile order (ring,
all-to-all), resource (copy engine, SMs or both) — and connect them by **tile-centric primitives** (p.4–6): signals
`producer_tile_notify`/`consumer_tile_wait`, `peer_tile_notify`/`peer_tile_wait`, host `rank_notify`/`rank_wait`; data
`tile_push_data`/`tile_pull_data` (SMs), `rank_copy_data` (copy engine); notify has release, wait acquire semantics.
**Tile-centric mapping** functions send tile ids to tensor slices, ranks and barrier channels: affine when sharding is
static (`src_rank = ⌊tile / ⌊M_per_rank/T_m⌋⌋`), lookup tables filled at run time for MoE routing (p.6); the software
pipeliner must not move loads across these primitives (p.6–7). Lowered on Triton with inline-asm primitives and NVSHMEM
symmetric memory (p.8). *Evidence* (8×H800): AG+GEMM 1.27× cuBLAS+NCCL (94.5% of FLUX), GEMM+RS 1.25× (1.28× FLUX),
MoE up to 20.76× an unfused baseline, end to end 1.32× PyTorch (p.9–11). *Caveats*: NVIDIA only; resource, order and
tile size are the user's choice. *Pinned*: XLA does the decomposition style — the SPMD partitioner rewrites AG+GEMM and
GEMM+RS into windowed loops, but the default threshold leaves it off (verified; **xla**) — and is adding the fused
style's prerequisites (experimental Triton collective kernels, a symmetric-memory mode for one-sided, device-initiated
collectives); TVM and tinygrad stay at operator granularity.

**GraCE** (`grace-osdi26`, OSDI 2026). *Problem*: kernels run for microseconds while launches cost 5–10 µs; one DALLE2
graph runs 743 kernels in 3.4 ms with CUDA graphs and 14 ms without (p.6). CUDA graphs record parameters by value and
forbid synchronizing calls, so in PyTorch 2 one CPU scalar or host copy disqualifies a whole FX graph (XLNet lost 413
kernels to one CPU tensor), mutable inputs are copied into static placeholders before every replay (24% of DALLE2's
time) and 29 of 116 TorchBench graphs got slower with graphs (p.3, p.6, p.12). *Idea*: (1) **graph-aware code
transformation**: find why capture was refused, trace it back, rewrite the program (a CPU scalar becomes a device
tensor, host-to-device copies move above the region) and re-lower (p.6, p.8–9); (2) **parameter indirection**: pass
`T**` instead of `T*` so a replay copies 8-byte pointers, not data — Triton kernels get the dereference from a
PTX-rewriting pass, closed vendor kernels a prelude kernel that patches their parameters on the device with
`cudaGraphKernelNodeSetParam` (p.6–10); (3) **selective graphs**: time "no graph", "graph" and "graph + indirection" per
region at capture and keep the fastest (p.7, p.10–11). *Evidence* (H100 NVL, PyTorch 2.4, 25 workloads): geomean +29%
over PyTorch 2's CUDA graphs, up to 3.36×, never slower than the better of graph and no graph; replay copies 3.0 GB →
8 B; compile time ×2.21 (p.12–14). *Caveats*: PyTorch 2.4 baseline; nothing for JAX/XLA. *Pinned* (verified): XLA
turns runs of ≥ 5 thunks into command buffers and, when buffer addresses change, updates the recorded graph instead of
copying into placeholders; IREE's HAL has indirection by design (binding-table slots resolved at execution), but its
CUDA graph command buffer rejects binding tables at 3.14.0, so reusable command buffers replay as re-encoded stream
launches (**iree**); TVM's `RewriteCUDAGraph` lifts capturable regions; tinygrad uses no CUDA graphs and compiles each
batch of launches into a host program that patches command buffers. None weighs graph against no graph per region.

**Allo** (`arxiv-2404-04815`, PLDI 2024). *Problem*: high-level synthesis needs restructuring, not just pragmas: a 1024³
GEMM with unrolling and pipelining still has initiation interval 128 because the floating-point accumulation is
loop-carried; a row-wise product with a row buffer gives II = 1 and 223× (p.5–6); calling one optimized kernel twice
duplicates it in hardware because the argument partitionings differ (p.6–7). *Idea*: decouple compute (split, reorder,
`unfold` loops into hardware instances, pipeline), memory (`buffer_at`, `reuse_at`, `partition`, `pack`),
communication (`relay` = a FIFO between stages) and data-type customizations (arbitrary-width integers, fixed point)
from the algorithm (p.9); a schedule is a sequence of verified rewrites in Exo's style, checked by simulation and an
equivalence checker (p.9–11). **Composable schedules**: `s.compose(sub)` replays a sub-schedule in the parent with
conflict checks over a dataflow graph that keeps function boundaries (p.13–14). **Memory layout as a type**: each
dimension is ⊥ (fully partitioned), `C_α` (cyclic), `B_α` (block) or ⊤ (none) in a subtyping lattice (⊥ <: C_α <: ⊤);
a call requires argument <: parameter, and a worklist dataflow analysis infers partitions across calls (p.14–16). FIFO
depths follow from production and consumption curves, `d = max_t(f_prod(t) − f_con(t) + 1)` (p.16–17). *Evidence*
(U280 FPGA): PolyBench up to 1099× unannotated Vitis HLS with < 20 schedule lines; GPT-2 at W4A8 up to 2.8× a
hand-written RTL accelerator and, for long outputs, 1.7× an A100 at 30 W vs 96 W (p.19–21). *Caveats*: W4A8 on the FPGA
vs fp16 on GPUs; batch-1 decoding favours FPGAs; hand-written schedules against a searching baseline. *Pinned*: no HLS
target in any of the four (verified for TVM). The ideas transfer: partition types are layout assignment with subtyping
(cf. XLA layout assignment, TIRx buffer layouts); `relay` FIFOs are mbarrier pipelines in warp-specialized kernels.

## Coverage matrix: which pinned system already does each idea (read in the pinned sources; — = not found)

| Idea (paper) | TVM 0.27 | tinygrad `20b7190` | XLA `97b8433` | IREE 3.14 |
|---|---|---|---|---|
| layout algebra over data and threads (Graphene, Tilus) | yes, for hand-written kernels: TIRx `TileLayout` | — (index arithmetic) | minor-to-major in HLO; register layouts inside Triton and emitters | MMA layout attributes, encodings |
| sub-byte and custom types (Tilus, Ladder) | int4, fp4, fp6, e8m0; block-scaled `GemmAsync` | fp8 only, no sub-byte dtypes | s1/s2/s4, u1/u2/u4, fp4, fp6, fp8, e8m0, block-scaling rewriter; no 3/5/6/7-bit | narrow-integer emulation pass |
| e-graph instruction selection (HARDBOILED) | — (registered intrinsics) | — (structural TC match) | — | — |
| e-graph tile optimization (Trinity) | — | — (destructive `graph_rewrite`) | — | — |
| reduction fusion with repair terms (Neptune) | — (fusion legality forbids it) | — | attention via cuDNN fMHA custom calls | one hand-coded instance: `online_attention` |
| fusion through DSM (FlashFuser) | building blocks, no automatic fusion | — | `num_ctas` per Triton GEMM only | — (no Hopper CUDA target) |
| memory-driven fission (MAGIS) | — (static planning) | — (planning in the JIT) | rematerialization (recompute, compress) | — (stream lifetimes) |
| dense microkernels + sparse iterators (TorchSparse++) | — (no SparseTIR in 0.27) | — | gather + dot + scatter only | — |
| tile-level comm–compute overlap (TileLink) | operator-level `R.ccl` | operator-level allreduce | windowed einsum (off by default), experimental Triton collectives, symmetric memory | multi-device HAL (not covered) |
| parameterized, selective graph replay (GraCE) | `RewriteCUDAGraph` lifting | no CUDA graphs; HCQ host programs patch command buffers | command buffers updated when addresses change | binding-table API; CUDA graphs only without binding tables |
| composable typed schedules for spatial hardware (Allo) | — (no HLS target) | — | — | — |

## How they search

| Paper | Space | Model | Measured | Cost |
|---|---|---|---|---|
| HARDBOILED | e-graph of rewrites | AST size (the schedule fixes the target) | — | ~1–4 s for conv1d |
| FlashFuser | loop order × tiles × cluster shape | minimax bytes/bandwidth per level | top 11 | ~6 min vs 8.1 h brute force |
| TorchSparse++ | dataflow × splits × tiles × fwd/bwd binding, per layer group | none | greedy, end to end | < 2 min |
| MAGIS | rewrites + fission tree + remat/swap | simulator + per-op latency cache | ops | 3-min budget |
| Tilus | tile sizes of one template | — | ~200 configurations | ~1 min |
| Trinity | e-graph of 10¹²–10²¹ programs | kernel count, then FLOPs per unit | ≤ 512 kernels on 8 GPUs | 203–1459 s |
| Neptune | template + MetaSchedule | learned cost model (1024 predicted, 16 measured per round) | 128 per setup | not reported |
| Ladder | layer-wise hints | LCM alignment | survivors | 17–44 min end to end |
| GraCE | 3 options per region | — | all | compile ×2.21 |

The shared recipe: a cheap model prunes to a handful, end-to-end measurement decides — first-order proxies mislead
(TorchSparse++'s mapping kernels, GraCE's replay copies, Trinity's kernel boundaries).

## What a successor compiler should take

1. **One layout algebra** for data, threads, banks, tensor memory, cluster CTAs and devices (CuTe/Graphene, Tilus,
   TIRx), with sub-byte packing and scale metadata as layout features (Tilus, Ladder), so dtype changes, swizzles and
   instruction legality are algebraic checks; TIRx's axis-tagged iterators are the closest starting point.
2. **A tile IR with explicit placement and effects** (Trinity), saturated under effect *and numerical-safety*
   analyses, with vector-level lifting rules (HARDBOILED) and repair-based reduction fusion (Neptune) as rewrites;
   associativity stays out of the e-graph, in specialized planners.
3. **The memory hierarchy as data**: every level with capacity and size-dependent bandwidth, so fusion, fission,
   spilling and rematerialization are one minimax decision (FlashFuser, MAGIS).
4. **Communication in the same IR**: tile-level signals with acquire/release semantics and mapping functions, on chip
   (DSM) and off chip alike; pipeliners treat signals as ordering constraints (TileLink, FlashFuser).
5. **Irregularity at the edges**: dense microkernels with sparse iterators and costed metadata stages; dynamic shapes
   through hoisted address math, padded maps and buckets (TorchSparse++, FlashFuser's binning by M).
6. **A runtime that replays parameterized graphs**: indirection tables, graphability as a compile-time goal,
   per-region cost–benefit (GraCE; IREE's binding tables show the API shape).
7. **Composable, verifiable schedules with typed interfaces** (Allo), so hand-tuned and searched pieces mix.
8. **Prune analytically, measure end to end**, against a living benchmark of current libraries on current GPUs.

## Tensor-network workloads (see **tensor-networks**, **itensor**)

Tensor networks (MPS/MPO, PEPS, DMRG, TEBD, circuit simulation) are long chains of contractions with three needs none
of the pinned compilers meets: **contraction-order planning** (verified: tinygrad's `einsum` permutes every operand to
output-then-summed letters, multiplies by broadcasting and sums once; TVM's `topi.einsum`, which `relax.einsum`
legalizes to, is one `te.compute` over all labels; XLA's algebraic simplifier can reorder nested dots by FLOPs, but
that option is off by default; JAX's `jnp.einsum` plans pairwise orders in Python before lowering), **block sparsity**
from symmetry sectors, and **SVD truncation** whose rank depends on the values, so shapes change every sweep.
- *Chains are GEMM chains*: small bond dimensions fit one SM (Graphene's fused MLPs); an MPS–MPO–MPS sandwich beyond
  227 KB is FlashFuser's DSM case, and its minimax cost model applies unchanged.
- *Order is associativity search*, which blows up e-graphs (HARDBOILED leaves associativity out; orders grow like the
  Catalan numbers): plan it with a dynamic program or hyper-optimizer (`opt-einsum-joss-2018`, `arxiv-2002-01935`) and
  saturate inside each pairwise contraction — Trinity's structure-first extraction.
- *Changing bond dimensions*: shape-generic kernels with hoisted address math and padding (TorchSparse++), buckets (pad
  χ to a multiple of the MMA tile), or symbolic shapes (Relax); static-shape XLA recompiles.
- *Block-sparse contractions* are grouped GEMMs over matching sector pairs with an indirection table (TorchSparse++'s
  dense microkernel + sparse iterator, TileLink's run-time tables); sector matching is a first-class cost, tune per
  group sharing a block structure; MoE grouped GEMMs are the closest production kernels.
- *SVD/QR in the loop* is no tensor-core primitive and syncs with the host for rank decisions, breaking graph capture
  as GraCE describes: keep ranks and thresholds on the device, hoist host work, decide per region; randomized SVD
  turns most of the work into matmuls.
- *Renormalization is a repair term*: running rescaling of long contractions is Neptune's online L2 norm/softmax
  pattern, fusable instead of materialized (example 01).
- *Precision, memory, distribution*: fp64 and complex are common and no paper treats complex types; XLA's default
  reduced-precision float32 GPU matmuls are a trap (**xla**); store environments narrow and contract wide (Ladder;
  validate per algorithm); fission along a bond index (MAGIS); AG+GEMM and GEMM+RS for distribution (TileLink).

## Open problems

1. **One algebra, all levels**: device meshes (Shardy), clusters, warpgroups, lanes, registers, TMEM and sub-byte
   packing in one layout algebra closed under product, division, swizzles and views — searched, not hand-written.
2. **Safe, scalable saturation**: repair derivation as an e-graph rewrite under a numerical-safety analysis (so the
   max-subtracting softmax is what gets found); whole layers without Mirage-style cuts; ILP extraction with capacities.
3. **Blackwell**: DSM fusion (H100-only so far) with 2-CTA `tcgen05` MMA and tensor memory, which TIRx models.
4. **Who splits?** One cost model for fusion, fission and rematerialization, in the fuser, scheduler or planner.
5. **A sparse tile IR**: TACO-style level formats (`taco-oopsla-2017`) meeting tile layouts.
6. **Automatic overlap**: a cost model for TileLink's resource, order and tile size; deadlock checks for its signals.
7. **Graphs with changing shapes**: indirection fixes addresses, not grid sizes — conditional/while command nodes,
   device-side launches or buckets, for decoding and tensor-network sweeps.
8. **Arbitrary widths** (3/5/6/7-bit, microscaled) as layouts; **global lifting** (HARDBOILED's hand-made block-sparse
   resampling; accept 3.6× more FLOPs when the roofline says so); **composition** of GPU schedules; **training**.

## Reading these papers critically

- **Regimes and baselines**: FlashFuser fixes M = 128, Trinity and Tilus measure decode shapes, Neptune batch 1; the
  baselines include TVM 0.9 and TASO (FlashFuser), PyTorch 2.4 (GraCE), an early BitBLAS (Tilus) and the authors' own
  systems (TorchSparse++, HARDBOILED); wins over compilers shrink against hand libraries (Neptune: 1.35× vs 1.07×).
- **Numerics**: Trinity's attention has no running max, and Neptune prints its attention repair with the wrong sign
  (p.13; twice more in the arXiv appendix): check every derived repair against Eq. 3 and Eq. 4, and test every derived
  kernel for overflow (example 01).
- **Hardware**: Hopper appears in FlashFuser, Tilus, Trinity, TileLink and GraCE; none uses tcgen05 or tensor memory.

## Examples (each ends with OK)

Environment `tn` (NumPy, SciPy); each runs in under a second on an Apple silicon Mac or an x86-64 PC and in under 2 s
on a Jetson AGX Orin, with the same counts and ratios everywhere (round-off differs by BLAS). `01_repair_fusion`
(repairs derived numerically from Eq. 5 and checked against Eq. 3/4 for softmax, L2 norm, RMSNorm + max; the
wrong-sign form fails Eq. 3; rolling and split-K attention match two-pass attention to 2e-16; at logit 104 in float32
the unnormalized form gives 256 of 1024 NaN outputs, the repaired one 8e-6 error; a one-pass L2 norm where the naive
one overflows; Welford fails Eq. 4 until the count joins the state), `02_layout_algebra` (CuTe composition,
complement and logical divide against brute force; Graphene's quad-pairs; Tilus's products, the mma operand layout and
the u8 → i6 view; the same layout as TIRx-style axis-tagged iterators; an XOR swizzle removing an 8-way bank conflict),
`03_sparse_conv` (gather-GEMM-scatter and implicit GEMM with −1 and padded maps, stride 1 and 2, against a dense 3-D
convolution; sorting by neighbour bitmask cuts issued MMA work from 2.3–2.5× to 1.6–1.9× the useful work),
`04_toeplitz_lifting` (1-D and 2-D convolution, down- and upsampling as Toeplitz matmuls; 16×16 DCT denoising as four
matmuls per tile; a model of tinygrad's tensor-core rule rejecting a single-channel convolution but accepting its
Toeplitz form).
