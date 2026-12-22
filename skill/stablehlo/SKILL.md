---
name: stablehlo
description: StableHLO at expert level — the opset and its spec (types incl. fp8/MX and quantized, all 121 ops, dot_general/gather/scatter/convolution dimension numbers, control flow, collectives, composite and custom_call), compatibility (VHLO, portable artifacts, version targets WEEK_4/WEEK_12, the compatibility expander, what breaks on older targets), the MLIR dialects (StableHLO, CHLO, VHLO: ODS, verifiers, type inference, passes), the reference interpreter from Python, dynamism and shape refinement, producers (JAX lowering and jax.export, PyTorch/XLA, TensorFlow) and consumers (XLA, IREE, TVM's importer), Shardy sharding, working with jaxlib's MLIR bindings, and reading or updating MHLO-era code. Load before producing, reading, serializing, transforming or debugging StableHLO.
---

# StableHLO

Pinned and validated (22 Dec 2026): openxla/stablehlo `0adc7cc` = **StableHLO 1.27.4** (what jaxlib 0.12.2 and XLA
`b154f08` were built with; release tags stop at v1.20.0), JAX/jaxlib 0.12.2, Shardy `b0fe948`, IREE 3.15.0.
"(verified)" = run with jax/jaxlib 0.12.2 (0.12.1 where a line says so) on macOS arm64; the examples also passed on
Linux x86-64 and aarch64
(Jetson) machines with NVIDIA GPUs (they pin the CPU where needed); everything else is read in the source at the pin.
Related: **xla** and **iree** (the compilers that consume StableHLO), **tensor-compilers** (how it compares with TVM
and tinygrad), **tvm-relax** (TVM's small StableHLO importer). Library ids: `stablehlo-source` (spec, docs, RFCs,
`.td` op definitions, passes, interpreter), `jax-source` (lowering and export), `xla-source`, `shardy-source`,
`iree-source`, `mlir-langref`, `mlir-ods`, `mlir-pass-infra`.

## Ground truth first

- Versions on the machine (verified; run in the openxla environment, see the note at the end):
  `python -c "import jax, jaxlib; from jaxlib.mlir.dialects import stablehlo as s; print(jax.__version__,
  s.get_current_version(), s.get_minimum_version(), s.get_api_version())"` → `0.12.2 1.27.4 0.9.0 9`.
- Where to look, in `stablehlo-source` (grep, don't guess):
  - op definitions: `stablehlo/dialect/StablehloOps.td` (121 ops), types `Base.td`, attributes `StablehloAttrs.td`;
  - what changed when: the version log in `stablehlo/dialect/VhloDialect.td` (e.g. 1.15 `async_start`/`async_done`
    and futures, 1.19 `collective_reduce`, 1.23 `exp2`/`log2`, 1.24 `fma`, 1.25 `f8E5M3FNU`, 1.26 `dot_general`
    `ext_operands` with `block_scaling_config`/`sparsity_config` (`vhlo.dot_general_v3`), 1.27 f16/bf16 complex);
  - versions: `stablehlo/dialect/Version.h` / `Version.cpp`; passes: `stablehlo/transforms/Passes.td`,
    `transforms/optimization/Passes.td`, `conversions/{linalg,tosa}/transforms/Passes.td`;
  - semantics: `docs/spec.md` (constraints and examples per op). When docs and code disagree, the code wins:
    `docs/interpreter_status.md` counts are stale, and the spec says "six collective ops" while listing seven.
- The Python API surface is jaxlib's `_stablehlo.pyi` stub (in `jaxlib/mlir/_mlir_libs/`).
- Most blog posts and model knowledge predate StableHLO 1.10: check the VHLO log before claiming an op or attribute
  exists.

## Mental model

| Layer | What it is | Stability |
|---|---|---|
| `stablehlo` dialect | the opset frameworks emit and compilers consume; only the latest op forms | specified; its text and plain bytecode carry **no** guarantee |
| VHLO (`vhlo`) | an add-only, versioned copy (`add_v1`, `exponential_v2`, `!vhlo.tensor_v1<…>`) used only to serialize | defines the guarantees |
| portable artifact | MLIR bytecode of VHLO downgraded to a target version, producer string `StableHLO_vX.Y.Z` | **5 years backward, 2 years forward** compatible (forward only if no newer features are used) (`docs/compatibility.md`) |
| CHLO (`chlo`) | client-side sugar from XlaBuilder (implicit broadcasting, erf, top_k, ragged_dot, …) | none: legalize or wrap before serializing |
| `func`, `builtin.module` | upstream MLIR (`func.func`, `func.call`, `func.return`) | covered |
| `sdy` (Shardy) | sharding annotations next to StableHLO (`sdy.mesh`, `#sdy.sharding`) | versioned separately (0.0.2; 0.0.1 for older targets) |
| MHLO | the XLA-internal dialect StableHLO started from | none; no longer on XLA's main import path (see xla) |

Why it exists: frameworks (JAX, PyTorch/XLA, TensorFlow, Reactant.jl, …) and compilers (XLA, IREE, LiteRT, CoreML
converters) evolve independently. Producers emit the latest opset, the VHLO machinery up- and downgrades, consumers
implement only the latest opset. The spec comes with an executable reference interpreter.

## Types (spec "Types"; `Base.td`)

- Ranked tensors only (`tensor<2x?xf32>`; no unranked), quantized tensors, `!stablehlo.token`, `tuple` (legacy HLO
  ABI), `!stablehlo.future<…>`; `memref` only through `custom_call` buffer targets. Scalars are rank-0 tensors.
- Integers: `i1` is bool; signed integers are **signless** `i2…i64` in MLIR text; unsigned `ui2…ui64`.
- Floats: `f16 bf16 f32 f64`; fp8 `f8E3M4 f8E4M3 f8E4M3FN f8E4M3FNUZ f8E4M3B11FNUZ f8E5M2 f8E5M2FNUZ f8E5M3FNU`;
  MX `f4E2M1FN f6E2M3FN f6E3M2FN f8E8M0FNU`; `tf32` only as a dot-algorithm precision; complex of f32/f64.
- Quantized: per-tensor `!quant.uniform<i8:f32, 0.5:3>`, per-axis `!quant.uniform<i8:f32:1, {0.5:3, 0.25:2}>`;
  real = (q − zero_point) × scale; `dot_general` needs a zero rhs zero point; hybrid (float lhs, quantized rhs) is
  defined. **jaxlib's MLIR contexts have no `quant` dialect** ("type created with unregistered dialect"); workaround
  (verified): `serialize_portable_artifact_str(text, "1.0.0")`, then `deserialize_portable_artifact(ctx, artifact)`,
  which loads `quant`; the interpreter then runs quantize/dequantize correctly.
- Bounded dynamic dimensions `tensor<?x4xf32, #stablehlo.bounds<16, ?>>` are largely unspecified (TF heritage).
- Integer overflow and out-of-bounds are implementation-defined; floating-point exceptions give IEEE default results
  without flags; a shape mismatch between `?` operands at run time is **undefined behaviour** (no shape-assert op).

## Ops (all 121, from `StablehloOps.td`)

| Group | Ops |
|---|---|
| unary elementwise | abs cbrt ceil convert count_leading_zeros cosine exponential exponential_minus_one exp2 floor imag is_finite log log_plus_one log2 logistic not negate popcnt real round_nearest_afz round_nearest_even rsqrt sign sine sqrt tan tanh |
| binary elementwise | add atan2 complex divide maximum minimum multiply power remainder shift_left shift_right_arithmetic shift_right_logical subtract and or xor |
| other elementwise | compare select clamp map reduce_precision bitcast_convert fma (1.24) |
| data movement | slice dynamic_slice dynamic_update_slice broadcast_in_dim concatenate reshape transpose reverse pad gather scatter sort iota constant |
| dynamic shapes | dynamic_broadcast_in_dim dynamic_reshape dynamic_iota dynamic_pad dynamic_gather dynamic_conv real_dynamic_slice get_dimension_size set_dimension_size |
| reductions, windows | reduce reduce_window select_and_scatter |
| linear algebra, NN | dot_general convolution fft cholesky triangular_solve batch_norm_training batch_norm_inference batch_norm_grad |
| control flow | if case while optimization_barrier, return (in regions) |
| collectives | all_reduce all_gather reduce_scatter all_to_all collective_permute collective_broadcast collective_reduce (1.19); async_start/async_done (1.15) wrap one collective or slice |
| processes, side effects | replica_id partition_id infeed outfeed send recv after_all |
| random numbers | rng_bit_generator (DEFAULT, THREE_FRY, PHILOX), rng |
| quantization | uniform_quantize uniform_dequantize |
| extensibility | custom_call composite tuple get_tuple_element |
| deprecated | broadcast create_token cross-replica-sum dot unary_einsum (to be removed: use broadcast_in_dim, after_all, all_reduce, dot_general, einsum; `stablehlo-legalize-deprecated-ops` rewrites only these five and, with its default `fail-on-unused`, fails on map and rng), einsum torch_index_select (future open; not rewritten; torch_index_select → gather). These and map, rng, tuple, get_tuple_element have 6 months of compatibility only (spec "Deprecated Operations") |

Details that matter:
- `dot_general`: `#stablehlo.dot<lhs_batching_dimensions, rhs_batching_dimensions, lhs_contracting_dimensions,
  rhs_contracting_dimensions>`; result dims = batch ++ lhs free ++ rhs free. `precision_config` = two of
  DEFAULT|HIGH|HIGHEST. Optional `algorithm = #stablehlo.dot_algorithm<lhs/rhs precision type, accumulation type,
  component counts, num_primitive_operations, allow_imprecise_accumulation>` (then precision must be DEFAULT; a
  backend must reject an algorithm it does not support, not fall back).
- gather/scatter dimension numbers have batching dims since 1.1 (`operand_batching_dims`,
  `start_indices_batching_dims` / `input_batching_dims`, `scatter_indices_batching_dims`).
- `if`/`case` branches take no block arguments (values are captured implicitly); `case` with an out-of-range index
  runs the **last** branch (spec "case"); `while` regions take the loop-carried values.
- `reduce` order is implementation-defined: body + init must form a monoid for portable results (float add does not).
- Side effects are ordered only through tokens (`after_all` joins them); everything else follows dataflow.
- Transcendental unary ops carry optional `result_accuracy` (atol, rtol, ulps, mode DEFAULT|HIGHEST|TOLERANCE).
- Collective `replica_groups` are a dense `tensor<GxNxi64>` or, since 1.16, `#stablehlo.replica_group_mesh_axes<mesh =
  @mesh, axes = [...]>`; cross-partition collectives need a `channel_handle`.

## Compatibility: serializing correctly

Path (`stablehlo/dialect/Serialization.cpp`): `stablehlo-legalize-to-vhlo` → `vhlo-to-version{target}` → bytecode
with producer `StableHLO_v<target>` (the requested patch is kept, e.g. `StableHLO_v1.27.4`, although the opset is
converted for `X.Y.0`) and the bytecode format of that version (`Version::getBytecodeVersion`: 6 for ≥ 0.15, 0 for
0.9.x). Deserializing reverses it up to the current version.

| Target | At the pin (verified) | Who uses it |
|---|---|---|
| `get_current_version()` | 1.27.4 (jaxlib 0.12.1: 1.25.3) | consumers of the same build only |
| WEEK_4 | 1.25.1 (jaxlib 0.12.1: 1.22.0) | `jax.export` (`Exported.mlir_module_serialized`) |
| WEEK_12 | 1.20.0 (jaxlib 0.12.1: 1.19.0) | XLA/PJRT's fallback when a plugin reports no version (`GetDefaultStablehloVersion` in `xla/pjrt/mlir_to_hlo.cc`; Shardy's own WEEK_12 is sdy 0.0.1) |
| `get_minimum_version()` | 0.9.0 | maximum forward compatibility |

- A downgrade succeeds only if every op, attribute and type exists in the target **and new features keep their
  default values** (a gather with batching dims, a non-default `result_accuracy`, …).
- For older targets run `stablehlo-compatibility-expander{target=X.Y.Z}` first. It rewrites only: batching-dim
  gather/scatter (< 1.1), `tan` (< 1.4), FileLineColRange locations (< 1.9), mesh replica groups (< 1.16),
  `exp2`/`log2` (< 1.23). There is **no** rewrite for `fma`, `collective_reduce`, async ops, new float types or new dot
  algorithms: those fail (verified: `fma` to 1.19.0).
- Legalize CHLO and `shape` ops first (`func.func(chlo-legalize-to-stablehlo)`, then
  `func.func(shape-legalize-to-stablehlo)`; `chlo-pre-serialization-pipeline` exists only in `stablehlo-opt`/C++, not
  in jaxlib's registry), or the serializer fails (verified for `chlo.erf`); XLA's serializer does this for you (see
  "JAX as the producer").
- Not covered: text, plain bytecode of the `stablehlo` dialect, unregistered attributes (`mhlo.sharding`,
  `mhlo.frontend_attributes`, …), numerics (`result_accuracy` only *requests* an accuracy; honouring it is target
  dependent), deprecated ops, `custom_call` targets.
- Identify an artifact without deserializing (verified): it starts with `ML\xEFR`, a version varint, then
  `StableHLO_v1.25.1\0`.

## Python with jaxlib (all verified)

A bare `ir.Context()` knows only `builtin` ("Dialect `func' not found for custom op 'func.func'"). Set it up as JAX
does:
```python
from jaxlib.mlir import ir, passmanager
from jaxlib.mlir._mlir_libs import _jax_mlir_ext
from jaxlib.mlir.dialects import stablehlo, chlo
def make_ctx():
    ctx = ir.Context(); reg = ir.DialectRegistry()
    _jax_mlir_ext.register_dialects(reg)          # func, arith, shape, tensor, vhlo, scf, ...
    ctx.append_dialect_registry(reg); ctx.load_all_available_dialects()
    stablehlo.register_dialect(ctx); chlo.register_dialect(ctx)
    return ctx
# or (private API): from jax._src.interpreters import mlir; ctx = mlir.make_ir_context()   # also loads sdy, mhlo
```

| Task | Call |
|---|---|
| parse, verify, print | `with ctx: m = ir.Module.parse(text)`; `m.operation.verify()`; `m.operation.get_asm(print_generic_op_form=True)`; `m.operation.write_bytecode(f)` |
| typed attributes | `stablehlo.DotDimensionNumbers(op.attributes["dot_dimension_numbers"]).lhs_contracting_dimensions`, `ComparisonDirectionAttr(...).value`, `GatherDimensionNumbers`, `ConvDimensionNumbers`, `DotAlgorithm`, `ResultAccuracyAttr` |
| build ops | `stablehlo.add(a, b)`, … under an `ir.Location` and `ir.InsertionPoint`; Python keywords get a `_`: `and_ or_ not_ if_ while_ return_` |
| serialize | `stablehlo.serialize_portable_artifact(module, "1.19.0", allow_other_dialects=False) -> bytes`; it converts `module` to VHLO **in place** (an `eval_module` on it afterwards silently returns `[]`): serialize a copy or re-parse |
| deserialize | `stablehlo.deserialize_portable_artifact(ctx, artifact) -> ir.Module` |
| text in, bytes out | `serialize_portable_artifact_str(text_or_bytecode, target)`; `deserialize_portable_artifact_str(bytes)` returns plain (non-portable) bytecode |
| versions | `get_current_version()`, `get_minimum_version()`, `get_api_version()` (9), `get_smaller_version(a, b)`, `get_version_from_compatibility_requirement(StablehloCompatibilityRequirement.WEEK_4)` |
| interpreter | `stablehlo.eval_module(module, [ir.DenseElementsAttr.get(np_array), ...]) -> [DenseElementsAttr]`; `np.array(result)` |
| passes | `stablehlo.register_stablehlo_passes()`, then `passmanager.PassManager.parse("builtin.module(func.func(chlo-legalize-to-stablehlo))").run(m.operation)`; `pm.enable_ir_printing()` |
| real error messages | binding errors are generic (`ValueError: failed to serialize module`): `ctx.attach_diagnostic_handler(lambda d: print(d) or True)` shows the MLIR diagnostic |

Passes registered in jaxlib: every pass of `transforms/Passes.td` (incl. `stablehlo-legalize-to-vhlo`,
`vhlo-to-version`, `vhlo-legalize-to-stablehlo`, `chlo-legalize-to-stablehlo`, `shape-legalize-to-stablehlo`,
`stablehlo-refine-arguments`, `stablehlo-refine-shapes`, `stablehlo-canonicalize-dynamism`,
`stablehlo-check-shape-assertions`, `stablehlo-compatibility-expander`, `stablehlo-legalize-composite-to-call`,
`stablehlo-legalize-quant-to-math`, `stablehlo-wrap-in-composite`, `stablehlo-legalize-deprecated-ops`,
`stablehlo-complex-math-expander`), plus `stablehlo-legalize-to-linalg`, `canonicalize`, `cse`, `symbol-dce`,
`sdy-*`. **Not** registered: `stablehlo-aggressive-simplification`, `stablehlo-aggressive-folder`,
`stablehlo-target-independent-optimization`, `stablehlo-legalize-to-tosa`, `reconcile-unrealized-casts`; `inline`
parses but did not inline `func.call`. The `stablehlo-opt` / `stablehlo-translate` command-line tools are in no wheel
(build StableHLO with CMake to get them).

IREE's `iree.compiler.ir` is a separate MLIR build: it parses `stablehlo`/`chlo`/`vhlo` text but has no `stablehlo`
Python module, and its objects cannot be mixed with jaxlib's. Exchange text or bytecode.

## JAX as the producer

- `jax.jit(f).lower(*args).as_text()` (with `debug_info=True` for `loc(...)`); `.compiler_ir("stablehlo")` gives an
  `ir.Module`. Dump every lowering: `JAX_DUMP_IR_TO=dir` (`JAX_DUMP_IR_MODES` defaults to `stablehlo`).
- Lowered modules carry `mhlo.num_replicas` / `mhlo.num_partitions` and `jax.result_info`; named JAX functions
  (`jax.nn.relu`) become private `func.func` + `func.call`; `fori_loop` with traced bounds becomes `stablehlo.while`.
- Closed-over arrays larger than `jax_embedded_constants_max_bytes` (1024 bytes) become extra arguments tagged
  `jax.const = true` instead of constants (jax-source `docs/internals/constants.md`); `jax.export` embeds them.
- `jax.export.export(jax.jit(f))(*avals)` → `Exported`: `mlir_module_serialized` is a VHLO portable artifact at
  **WEEK_4 = 1.25.1** (verified; 1.22.0 up to jaxlib 0.12.1), `calling_convention_version` 10 (supported 9…10),
  `in_avals`/`out_avals` (with symbolic dims), `platforms`, `nr_devices`, `uses_global_constants`; `.mlir_module()`
  gives text, `.serialize()` / `jax.export.deserialize()` wrap it in a FlatBuffer. `in_shardings_hlo` is unused since
  March 2026.
- **JAX's own promise** for a serialized `Exported` (jax-source `docs/export/export.md`, "Compatibility guarantees"):
  `.deserialize` and `.call` work on a JAX up to **6 months newer** than the exporting one ("6 months backward
  compatibility", for archives) and up to **3 weeks older** ("3 weeks forward compatibility", for consumers deployed
  before the export). The 3 weeks are how long JAX waits before lowering to a new custom-call target
  (`--jax_export_ignore_forward_compatibility=1` skips the wait); calling-convention versions older than 6 months may
  be dropped. The portable artifact's 5-year/2-year window does not extend this: custom calls and the calling
  convention are outside StableHLO's guarantee.
- JAX serializes through **XLA's** `SerializeUsingVersionedStablehlo` (`xla/pjrt/mlir_to_hlo.cc`; target =
  min(requested, current)): complex-math expander → `stablehlo-ext-chlo-preserve-high-level-ops` (CHLO acos, acosh,
  asin, asinh, atanh, cosh, sinh, erf, erfc, mulhi, ragged_dot, top_k, scan become `stablehlo.composite "chlo.<op>"`
  with a `@chlo.<op>.impl` decomposition) → CHLO legalization → compatibility expander → CHLO and shape legalization →
  VHLO. JAX's backends set `serialize_with_sdy`, so `sdy.mesh`/`#sdy.sharding` stay native (downgraded to the Shardy
  target); the Shardy round-trip export runs only without it. `lax.top_k` arrives as `stablehlo.composite
  "chlo.top_k"` (verified). `jnp.exp2` still arrives as `exponential(x·ln 2)` although 1.25.1 has `exp2`: JAX's own
  lowering (`_exp2_lower`) expands it whenever it lowers for export (`is_forward_compat()`), before XLA's serializer;
  `jax.config.update("jax_export_ignore_forward_compatibility", True)` keeps `stablehlo.exp2` (verified, 0.12.2). The
  same serializer is `jax._src.lib._jax.mlir.serialize_portable_artifact(module, target)` (private; works on a copy,
  accepts CHLO) — unlike the plain jaxlib binding above.
- Export refuses custom calls whose targets are not in `_CUSTOM_CALL_TARGETS_GUARANTEED_STABLE` ("Cannot serialize
  code with custom calls whose targets have no compatibility guarantees") unless you pass
  `disabled_checks=[jax.export.DisabledSafetyCheck.custom_call(name)]`.

## Dynamism and shape refinement

- Kinds: unbounded `?` (dynamic batch), bounded (`#stablehlo.bounds`), shape polymorphism (dynamism comes only from
  input shapes, so it can be refined away), data-dependent (JAX does not trace it).
- A JAX shape-polymorphic export (verified): public `@main(tensor<?x3xf32>)` computes the dimension with
  `get_dimension_size`, checks it with `custom_call @shape_assertion(...)`, and calls the real body with the dimension
  as an argument marked `jax.global_constant`; shape arithmetic is `i32` tensor math feeding `dynamic_reshape`,
  `dynamic_broadcast_in_dim`, `dynamic_iota`, `dynamic_pad`, `real_dynamic_slice`.
- Back to static shapes (verified): `builtin.module(stablehlo-refine-arguments{types='tensor<5x3xf32>'},
  stablehlo-refine-shapes, func.func(stablehlo-canonicalize-dynamism), func.func(stablehlo-check-shape-assertions),
  func.func(canonicalize))`. Refinement folds the shape math and needs a single entry point, one block, no recursion
  and consistent call shapes ("Failed to converge StablehloRefineShapes", "refined with incompatible refinement keys"
  otherwise). XLA's helper: `jax._src.lib._jax.mlir.refine_polymorphic_shapes(bytecode, ...)`.

## CHLO, composite, custom_call

- CHLO (51 ops in `ChloOps.td`): `broadcast_{add,subtract,multiply,divide,maximum,minimum,power,remainder,atan2,and,
  or,xor,shift_*,complex,next_after,polygamma,zeta,compare,select}`, math (`acos acosh asin asinh atan atanh cosh sinh
  tan erf erfc erf_inv lgamma digamma bessel_i1e square is_inf is_neg_inf is_pos_inf conj next_after polygamma zeta`),
  `constant`, `constant_like`, `ragged_dot`, `top_k`, `scan`, `mulhi`.
- `chlo-legalize-to-stablehlo`: static broadcasting becomes `broadcast_in_dim` + the op; dynamic broadcasting becomes
  `shape.shape_of` / `shape.cstr_broadcastable` / `shape.assuming` + `dynamic_broadcast_in_dim`, which
  `shape-legalize-to-stablehlo` **cannot** remove at the pin (verified; the repo's own test expects that failure).
  JAX avoids it by computing shapes in StableHLO directly. `chlo.erf` (f32) becomes a ~41-op rational approximation.
- `composite`: a named op with `composite_attributes`, a `decomposition` function and a `version`; inlining the
  decomposition must preserve semantics (otherwise use `custom_call`). Consumers either match the name or inline it
  (`stablehlo-legalize-composite-to-call{except=...}`); `stablehlo-wrap-in-composite{op-names=...}` creates them.
- `custom_call`: `call_target_name`, `has_side_effect`, `backend_config` (string, or a dictionary from 1.3),
  `api_version` (4 = XLA's typed FFI), `called_computations`, `output_operand_aliases`; opaque and not portable.

## Reference interpreter

- A tree-walking evaluator (`stablehlo/reference/Ops.cpp`): one branch per op, values in a scope, collectives through
  a process grid. Slow but readable: use it as the semantic and numeric oracle.
- `eval_module` (`reference/Api.cpp`) picks `main` (or the only function), **specializes dynamic shapes to the inputs
  and lowers quantized ops first, changing the module in place** (verified), and checks the exact input types. A
  module without any `func.func` (e.g. one already serialized to VHLO) returns `[]` without error.
- It **aborts the whole process** (`report_fatal_error`, no Python exception) on results that stay dynamic, on ops
  outside StableHLO (leftover `chlo.*`: `Unsupported op: …`) and on "decomposable" ops (`batch_norm_*`, `cholesky`,
  `rng`, `rng_bit_generator`, and the deprecated `broadcast`, `create_token`, `cross-replica-sum`, `dot`, `einsum`,
  `unary_einsum`, `torch_index_select`; `map`, `tuple`, `get_tuple_element` do run). Run risky inputs in a subprocess.
  `dot_general` algorithms are ignored; `composite` runs its decomposition.
- The command line (`stablehlo-translate --interpret f.mlir --args="[dense<...> : tensor<...>]"`) needs a source
  build; its tests use `check.expect_eq_const`, `interpreter.run_parallel` and `interpreter.probe`.

## Consumers

- **XLA**: imports StableHLO and converts it to HLO (see xla); through PJRT the framework serializes at the smaller
  of its own and the plugin's version.
- **IREE** (`compiler/plugins/input/StableHLO/Conversion/Passes.cpp`): accepts StableHLO text **or** portable
  artifacts (`input_type="stablehlo"`, verified); deserializes, inlines composites, lowers quantization, legalizes
  CHLO, turns control flow into SCF, flattens tuples, canonicalizes dynamism and converts to linalg/LinalgExt with
  StableHLO's own linalg patterns. Run: `iree.compiler.compile_str(text, target_backends=["llvm-cpu"],
  input_type="stablehlo")` and `iree.runtime.load_vm_flatbuffer(vmfb, driver="local-task").main(*arrays)` (verified).
- **TVM**: `tvm.relax.frontend.stablehlo.from_stablehlo(module_or_text, input_info)` (tvm-source
  `python/tvm/relax/frontend/stablehlo/stablehlo_translator.py`) converts about 20 op kinds (elementwise math,
  broadcast_in_dim, constant, convolution, dot_general, reduce, reduce_window, reshape) through jaxlib's bindings;
  `reduce` only with an `add` body, `reduce_window` only with `maximum`, one function, text or `ir.Module` (no portable
  artifacts): enough for small models, not a general importer.
- Others (`docs/awesome.md`): Google AI Edge / LiteRT, stablehlo-coreml, Model Explorer; producers PyTorch/XLA
  (`torch_xla.stablehlo.exported_program_to_stablehlo`; its tutorial in the repo pins torch 2.5: dated), TensorFlow
  (`XlaCallModule`), Reactant.jl, GoMLX.

## Sharding

- Legacy (GSPMD): `mhlo.sharding = "{devices=[2,1]0,1}"` strings and `custom_call @Sharding`; not part of the spec.
- Current JAX: Shardy, `sdy.mesh @mesh = <["x"=2, "y"=4]>`, `#sdy.sharding<@mesh, [{"x"}, {}]>` on arguments and
  results, `sdy.sharding_constraint`, `sdy.manual_computation` (`shardy-source` docs). Serialized natively (only
  stablehlo, chlo, sdy, func and mpmd allowed) or round-tripped through custom calls and string attributes.

## Error messages

| Message | Meaning, fix |
|---|---|
| `failed to legalize operation 'vhlo.fma_v1' that was explicitly marked illegal` … `failed to convert VHLO to v1.19.0` | an op or feature newer than the target: raise the target (≥ 1.24.0 for `fma`) or rewrite the op; the compatibility expander helps only for the five cases it rewrites |
| `target version X is greater than current version 1.27.4` / `less than minimum supported 0.9.0` | fix the target `#.#.#` |
| `failed to legalize unresolved target materialization from ('tensor<4xf32>') to ('!vhlo.tensor_v1<...>')` | a foreign op (CHLO, shape, arith, sdy) is left: legalize it first, or `allow_other_dialects=True` |
| `failed to deserialize portable artifact using StableHLO_v1.27.4` | the artifact is newer than this build, damaged, or not StableHLO |
| `'stablehlo.add' op requires the same shape for all operands and results` | a verifier error: fix the types |
| `Dialect `func' not found for custom op 'func.func'` | a context without the registry (recipe above) |
| `dynamic result types are not supported at the moment` (process aborts) | the interpreter needs static shapes |
| `Operation ... is unsupported at the moment. However, this operation can be decomposed` (aborts) | the interpreter met a decomposable or deprecated op |
| `Unsupported op: %0 = chlo.erf …` (aborts) | a non-StableHLO op reached the interpreter: legalize CHLO first |

## Recognising and updating older code

- `mhlo.*` ops → `stablehlo.*`; `jax.experimental.export` → `jax.export`; jax2tf / `XlaCallModule` → legacy.
- `dot`, `broadcast`, `unary_einsum`, `create_token`, `cross-replica-sum` → `dot_general`, `broadcast_in_dim`,
  `einsum`, `after_all`, `all_reduce`; `einsum` → `dot_general`; `torch_index_select` → `gather`.
- Dense-tensor attributes (`broadcast_dimensions = dense<[1]> : tensor<1xi64>`) → arrays (`dims = [1]`).
- Batched gathers built from concatenated iota indices → batching dims (1.1).
- GSPMD `mhlo.sharding` strings → `sdy` attributes; building `stablehlo-translate` to interpret →
  `stablehlo.eval_module`.

## Examples (each prints what it shows and ends with OK)

`01_lower_jax_to_stablehlo` (what JAX emits), `02_parse_walk_verify` (bindings, typed attributes, builders, verifier and
parse errors), `03_portable_artifact_versions` (targets, VHLO, a too-old target, the expander, what `jax.export`
writes), `04_shape_poly_export` (symbolic batch, dynamic ops, refinement two ways), `05_interpreter_and_iree`
(executing StableHLO without XLA), `06_chlo_decomposition` (CHLO legalization, composites in exports).
