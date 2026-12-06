---
name: tvm-relax
description: TVM 0.27's Relax graph IR and the Relax VM at implementation depth — the IR (types on every expression, symbolic shapes, dataflow blocks, purity, call_tir and its siblings, BlockBuilder normalization), building modules in TVMScript or with the BlockBuilder and TE, frontends (PyTorch ExportedProgram with dynamic dims, ONNX, relax.frontend.nn, the small StableHLO importer), the pipelines (default_build, get_default_pipeline per target, zero, static_shape_tuning) and what each pass does inside (LegalizeOps, AnnotateTIROpPattern, FuseOps post-dominator fusion, FuseTIR, CallTIRRewrite, StaticPlanBlockMemory, VMShapeLower and the shape heap), the VM (4 opcodes, bytecode, executable format, builtins, allocators, compiled mode), pattern matching and rewriting, BYOC and library dispatch, GPU compilation with dlight (and the silent no-schedule trap), LLM runtime builtins (paged KV cache), disco and relax.distributed, debugging instruments and the errors you will see, and updating Relay-era or StructInfo-era code. Load before importing, compiling, optimizing or debugging models with TVM.
---

# Relax (TVM's graph IR) and the Relax VM

Pinned and validated: `apache-tvm` 0.27.0.post1 with `apache-tvm-ffi==0.1.14.post0` (see **tvm**). Relax replaced
Relay, which no longer exists. "(verified)" = run at these pins on macOS (llvm CPU and Metal GPU) and, where it says
so, on NVIDIA GPUs: sm_87 (Jetson AGX Orin), sm_90 (H100), sm_100 (B200), sm_120 (RTX Blackwell). Library ids:
`tvm-source` (`include/tvm/relax/`, `src/relax/{ir,op,analysis,transform,backend/vm,backend/contrib,distributed}`,
`python/tvm/relax/`, runtime `src/runtime/vm/`, disco `src/runtime/extra/disco/`, docs `docs/arch/{relax_vm,fusion,
external_library_dispatch}.rst` and `docs/deep_dive/relax/`), paper `arxiv-2311-02103` (Relax). Related: **tvm**
(IR core, passes), **tvm-tensorir** (scheduling the PrimFuncs Relax produces: dlight, MetaSchedule),
**tvm-backends** (targets, export, runtime), **stablehlo** (for the importer).

## Ground truth first

- `python -c "import tvm, tvm_ffi; print(tvm.__version__, tvm_ffi.__version__)"` → `0.27.0.post1 0.1.14.post0`.
  Backends compiled into a build: `tvm_ffi.registry.list_global_func_names()` (BYOC `relax.ext.*`, NCCL
  `runtime.disco.nccl.*`); the macOS wheel has no `relax.ext.*` at all, and no PyPI wheel has NCCL (see Disco).
  `tvm.support.libinfo()` cannot tell you: a pure-Python stub with fixed values (USE_NCCL "ON", USE_METAL "OFF").
- The code beats docs, blog posts and MLC-LLM code from 2023–24: 0.27 renamed core APIs (next section). Grep
  `python/tvm/relax`, `src/relax`, `src/runtime/vm` before using an API.
- Validate with a 20-line script: build a module, `mod.show()`, compile, run on the VM, compare with NumPy (a CPU
  compile takes about a second).

## Update old code first (verified)

| Old code / docs | 0.27 |
|---|---|
| `relax.TensorStructInfo/ShapeStructInfo/TupleStructInfo/FuncStructInfo/ObjectStructInfo/PrimStructInfo` | `relax.TensorType/ShapeType/TupleType/FuncType/ObjectType` (= `AnyType`), `tvm.ir.PrimType` |
| `expr.struct_info`, `func.ret_struct_info`, op attribute `FInferStructInfo` | `expr.ty`, `func.ret_ty`, `FInferType` (`include/tvm/relax/op_attr_types.h`) |
| `R.call_tir(f, args, out_sinfo=, tir_vars=)`, `sinfo_args=`, `Call.sinfo_args` | `R.call_tir(f, args, out_ty=)` (symbolic ints go into `args`), `ty_args=`, `Call.ty_args` |
| `relax.analysis.well_formed(m) -> bool` | raises on the first violation; `check_well_formed(m)` returns a bool |
| `relax.PrimValue`, `relax.StringImm`, `relax.Constant`, `R.Prim(value=)` | `relax.prim_value()`, `tvm.ir.StringImm`, `relax.const()` → `tvm.ir.GenericConst`; `R.Prim(dtype)` |
| `relax.build(mod, target)` | `tvm.compile(mod, target)` (routes to `relax.build`; `relax.build(..., exec_mode="compiled")` for compiled mode) |
| `VMBuiltinLower` | `LowerRuntimeBuiltin` (the old name warns) |
| `vm.profile()`, `VirtualMachineProfiler`, `tvm.runtime.profiling` | removed: `vm.time_evaluator`, `vm.set_instrument`, `PassTimingInstrument` |
| Relay anything | gone: `relax.frontend.torch.from_exported_program`, `relax.frontend.onnx.from_onnx` |

The printer shows symbolic dims as function type parameters: `def main[n](x: R.Tensor((n, 16), dtype="float32"))`.

## Mental model and why

- An `IRModule` mixes Relax functions (graph level) and TensorIR PrimFuncs (loop level). Design goals
  (`docs/deep_dive/relax/abstraction.rst`; Relax paper): first-class symbolic shapes, cross-level abstraction (graph
  code calls kernels directly, so passes can move work across the boundary), composable passes. Compilation is a
  chain of IRModule → IRModule passes; print the module after any of them.
- Every expression has a type in `ExprNode::ty`. `TensorType(shape=None, dtype="float32", vdevice=None, ndim=-1)`
  (pass `ndim=` by keyword) carries symbolic `PrimExpr` dims (`n`, `n*2`). Types are inferred eagerly: the
  BlockBuilder's normalizer (`src/relax/ir/block_builder.cc`) calls each op's `FInferType` as bindings are emitted,
  binds nested calls to fresh vars (A-normal form) and runs `FNormalize`. Unknown or symbolic values are **not**
  compile errors: runtime checks (`check_tensor_info`, `match_shape`) are inserted at function boundaries.
- Return annotations are not assertions: a contradicting one is accepted, and checked at run time (`loc=return`)
  only until a pass rebuilds the function (mutating passes such as LegalizeOps replace an incompatible `ret_ty`,
  `expr_functor.cc`): `-> R.Tensor(("n", 15))` on an `(n, 16)` result runs silently. Assert with `R.match_cast`.
- `R.call_tir(prim_func, (args...), out_ty=R.Tensor(...))` is the cross-level call in destination-passing style; the
  output type is in the call, so shape inference never looks inside kernels. Siblings: `call_tir_inplace`,
  `call_tir_with_grad`, `call_dps_packed` (an external DPS function), `call_pure_packed`, `R.call_packed` (impure).
- `with R.dataflow():` blocks are pure regions (no `If`, no impure calls; `DataflowVar`s are local unless
  `R.output`). FuseOps works only inside them. Impure code needs `@R.function(pure=False)` outside dataflow blocks.
- The VM is tiny: **4 opcodes** (`Call`, `Ret`, `Goto`, `If`; `include/tvm/runtime/vm/bytecode.h`); allocation,
  shape checks, kernels, tuples and closures are all `Call`s of function-table entries.

## Building IR (verified)

```python
import numpy as np, tvm
from tvm import relax, tirx, topi
from tvm.script import ir as I, relax as R

@I.ir_module
class MLP:
    @R.function
    def main(x: R.Tensor(("n", 16), "float32"), w: R.Tensor((16, 4), "float32")) -> R.Tensor(("n", 4), "float32"):
        R.func_attr({"tir_var_upper_bound": {"n": 128}})   # optional: lets memory planning size buffers statically
        with R.dataflow():
            y = R.nn.relu(R.matmul(x, w))
            R.output(y)
        return y

n = tirx.Var("n", "int64")                              # a symbolic dim (T.int64() here would be named "v")
x = relax.Var("x", relax.TensorType((n, 16), "float32"))
w = relax.Var("w", relax.TensorType((16, 4), "float32"))
bb = relax.BlockBuilder()
with bb.function("main", [x, w]):
    with bb.dataflow():
        mm = bb.emit(relax.op.matmul(x, w))             # mm.ty == R.Tensor((n, 4)) via FInferType
        out = bb.emit_te(topi.nn.relu, mm)              # adds a PrimFunc "relu" and an R.call_tir to it
        gv = bb.emit_output(out)
    bb.emit_func_output(gv)
mod = bb.finalize()
relax.analysis.well_formed(mod)                         # raises if malformed
```
- TVMScript types: `R.Tensor(shape, dtype)` / `R.Tensor(ndim=2, dtype=...)`, `R.Shape(...)`, `R.Tuple(...)`,
  `R.Prim("int64")` (a scalar parameter; pass a Python int), `R.Object`/`R.Any`, `R.Callable`.
  `R.match_cast(v, ty)` binds new symbolic vars from runtime values. Module level: `I.module_attrs`,
  `I.module_global_infos`, `I.vdevice`.
- `bb.call_te(topi_fn, *args)` / `emit_te` create PrimFuncs from TE: exactly how LegalizeOps lowers ops.
- Nodes: shared `tvm.ir.Var/Call/Tuple/TupleGetItem/GlobalVar/GenericConst/StringImm`; Relax-only `ShapeExpr,
  DataflowVar, MatchCast, VarBinding, BindingBlock, DataflowBlock, SeqExpr, If, Function, ExternFunc`. Function
  attributes: `global_symbol`, `Primitive`, `Codegen`, `Composite`, `relax.force_pure`, `num_input` (parameters after
  it are weights), `tir_var_upper_bound`, `tir_var_lower_bound`.

## Frontends

```python
import torch
from torch.export import export, Dim
from tvm.relax.frontend.torch import from_exported_program
ep = export(model.eval(), (torch.randn(2, 3, 16, 16),), dynamic_shapes={"x": {0: Dim("batch", min=1, max=64)}})
mod = from_exported_program(ep, keep_params_as_input=False, unwrap_unit_return_tuple=True,
                            custom_convert_map={"relu.default": my_relu})   # fn(node, importer) -> relax expr
```
- `from_exported_program` (`frontend/torch/exported_program_translator.py`) runs `ep.run_decompositions()` first
  (unless `run_ep_decomposition=False` or the program holds sparse tensors), checks every ATen op up front
  (`AssertionError: Unsupported function types ['special_i0e.default']`), binds buffers and constants always and
  parameters unless `keep_params_as_input=True` (then `num_input` and `attrs["params"]`), returns a tuple unless
  `unwrap_unit_return_tuple`. Dynamic dims get torch's symbol name (`s77`), **not** the `Dim` name; `Dim(min, max)`
  becomes `tir_var_lower_bound/upper_bound`. Verified: matched torch to ~2e-8 with one executable for batch 1 and 5.
- A graph with `aten._assert_async` becomes an impure function, and one with `torch.cond` gets no dataflow block:
  run `relax.transform.ConvertToDataflow()` before fusing.
- Also `from_fx(gm, input_info)`, `relax_dynamo()` (a `torch.compile` backend), ONNX `from_onnx(model, shape_dict,
  dtype_dict="float32", opset, keep_params_in_input=False)` (converters are `OnnxOpConverter` classes with
  `_impl_v<opset>`).
- `relax.frontend.nn` (MLC-LLM's PyTorch-like API): subclass `nn.Module` (`nn.Linear/Embedding/RMSNorm/KVCache`,
  `nn.op.*`), then `mod, params = model.export_tvm({"forward": {"x": nn.spec.Tensor(["seq_len", 4096],
  "float16")}})`.
- StableHLO: `relax.frontend.stablehlo.from_stablehlo(module_or_text, input_info)` converts 20 StableHLO ops (add,
  broadcast_in_dim, constant, convolution, cosine, divide, dot_general, exponential, maximum, minimum, multiply,
  reshape, reduce (sum only), reduce_window (max only), round_nearest_afz, rsqrt, sine, sqrt, subtract, return),
  `chlo.sinh` and `func.return`; one output (`stablehlo_translator.py`). Its table also lists `stablehlo.cosh`, which
  is not a StableHLO op: JAX lowers cosh to `chlo.cosh`, which the importer does not map.
  Needs `jax` + `jaxlib` (not in the examples' `tvm` env): for small graphs, not a general JAX import path.

## Compile, run, deploy (verified)

```python
target = tvm.target.Target("llvm")                   # "metal", {"kind": "cuda", "arch": "sm_90a"}, ...
ex = tvm.compile(mod, target, relax_pipeline=relax.get_default_pipeline(target))
vm = relax.VirtualMachine(ex, tvm.cpu())             # memory_cfg="pooled" (default) | "naive"
out = vm["main"](tvm.runtime.tensor(x_np), tvm.runtime.tensor(w_np)).numpy()
ex.export_library("model.so")                        # kernels + bytecode + constants in one shared library
vm2 = relax.VirtualMachine(tvm.runtime.load_module("model.so"), tvm.cpu())
```

| Pipeline | Passes, in order | When |
|---|---|---|
| `"default"` = `"default_build"` (`relax/pipeline.py`) | DispatchSampling, DispatchSortScan, LegalizeOps, RewriteDataflowReshape, ToNonDataflow, RemovePurityChecking, CallTIRRewrite, StaticPlanBlockMemory, RewriteCUDAGraph, LowerAllocTensor, KillAfterLastUse, LowerRuntimeBuiltin, ComputePrimValue, VMShapeLower, AttachGlobalSymbol | what `tvm.compile` uses on non-GPU targets: **no fusion** |
| `get_default_pipeline(target)` (`backend/<target>/pipeline.py`) | library dispatch + legalize (LegalizeOps, AnnotateTIROpPattern, FoldConstant, FuseOps, FuseTIR, and on GPUs dlight `ApplyDefaultSchedule(Matmul, GEMV, Reduction, GeneralReduction, Fallback)`) + dataflow lowering + finalize (CUDA adds RewriteCUDAGraph) | chosen automatically when `"gpu" in target.keys`; pass it explicitly on CPU |
| `"zero"` | LegalizeOps, AnnotateTIROpPattern, FoldConstant, FuseOps, FuseTIR (+ MetaScheduleApplyDatabase if a database is active) | pre-optimize, then `tvm.compile` |
| `"static_shape_tuning"` | DecomposeOpsForInference, CanonicalizeBindings, zero, MetaScheduleTuneIRMod, MetaScheduleApplyDatabase (+ weight prepacking, LiftTransformParams) | tuning |

- Verified: matmul+add+relu+mul+add ran 35 VM calls with `default_build` and 15 with the fusing pipeline (one
  `fused_matmul_add_relu_multiply_add1` kernel). CPU PrimFuncs are never scheduled by default (no dlight): tune with
  MetaSchedule for speed. Why CPU keeps `default_build` (`vm_build.py`): the fusing pipeline can drop
  `call_pure_packed` calls whose results are unused but whose side effects are relied upon.
- Weights: `relax.transform.BindParams("main", {"w": tvm.runtime.tensor(W)})` puts them in the constant pool; or keep
  them as parameters (`num_input`) and run `LiftTransformParams()` to split weight-only preprocessing into
  `main_transform_params`.
- `relax.build(mod, target, exec_mode="compiled")` compiles the VM program itself to a host function `__vmtir__main`.
- `@relax.register_pipeline("name")` registers a **factory** returning a `tvm.transform.Pass` (`get_pipeline(name,
  **kwargs)` calls it; decorating a Pass fails at use with a `TypeError`); `relax_pipeline=` also takes a Pass.

## What the passes do

| Pass | Mechanism | Source |
|---|---|---|
| LegalizeOps | op → `bb.call_te(topi...)` PrimFunc + `call_tir`; priority: custom map > `FLegalize` > `FCallPacked` > leave it. Needs known argument and output shapes (unless the op says otherwise); `enable_warning=True` reports skipped ops | `src/relax/transform/legalize_ops.cc`, `python/tvm/relax/transform/legalize_ops/` |
| AnnotateTIROpPattern | PrimFunc attribute `op_pattern` from load/store index analysis: kElemWise 0, kBroadcast 1, kInjective 2, kCommReduce 3, kOutEWiseFusable 4 (matmul/conv), kTuple 7, kOpaque 8 | `src/relax/analysis/tir_op_pattern_kind.cc` |
| FuseOps | post-dominator fusion (ported from Relay) inside dataflow blocks: three phases (out-elementwise-fusable + elementwise; injective; tuples) with union-find; groups become Relax functions with `Primitive`, named `fused_<ops>`. Unannotated PrimFuncs are opaque (nothing fuses); `relax.FuseOps.max_depth` (256) limits groups | `src/relax/transform/fuse_ops.cc`, `src/relax/analysis/graph_partitioner.cc` |
| FuseTIR | inlines each Primitive function's PrimFuncs into one PrimFunc (symbolic var matching, buffer substitution, block renaming) | `src/relax/transform/fuse_tir.cc` |
| RewriteDataflowReshape | reshape-like `call_tir` → `relax.reshape` (later a zero-copy view) | `rewrite_dataflow_reshape.cc` |
| CallTIRRewrite | `builtin.alloc_tensor` per output + a plain DPS call `f(inputs..., outputs...)` | `call_tir_rewrite.cc` |
| StaticPlanBlockMemory | storage tokens with reference counts, reuse pools per (scope, dtype); symbolic sizes reuse only when provably equal or bounded by `tir_var_upper_bound` | `static_plan_block_memory.cc` |
| LowerRuntimeBuiltin | ops → `vm.alloc_storage`, `vm.builtin.reshape/shape_of/make_closure/...` (`FLowerBuiltin`) | `src/relax/backend/vm/lower_runtime_builtin.cc` |
| VMShapeLower | an int64 **shape heap** with one slot per symbolic expression; `vm.builtin.check_tensor_info` + `match_shape` at every boundary; derived dims computed by a generated host `shape_func`; shapes built with `make_shape` | `src/relax/backend/vm/vm_shape_lower.cc` |
| ComputePrimValue / RewriteCUDAGraph | symbolic values → host functions / CUDA-graph capture of static regions (with `relax.backend.use_cuda_graph=True`; look for `vm.builtin.cuda_graph.run_or_capture` and `get_cached_alloc` in `ex.as_text()`) | `compute_prim_value.cc`, `rewrite_cuda_graph.cc` |

Others (`python/tvm/relax/transform/`): CanonicalizeBindings, DeadCodeElimination, EliminateCommonSubexpr,
ConvertToDataflow, ToMixedPrecision, DecomposeOpsForInference, ConvertLayout, AlterOpImpl, BindSymbolicVars,
LambdaLift, InlinePrivateFunctions, Gradient, FuseOpsByPattern, MergeCompositeFunctions, RunCodegen,
MetaScheduleApplyDatabase/TuneIRMod, LazyTransformParams, FastMathTransform.

## The VM (`src/relax/backend/vm/`, `src/runtime/vm/`)

- Codegen (`codegen_vm.cc`): each Relax function → bytecode through `ExecBuilder`; remaining PrimFuncs go to
  `tvm.tirx.build`; `VMLink` produces the executable (`vm_build.py`). Parameters are registers 0..n−1; `If` becomes
  `vm.builtin.read_if_cond` + `If`/`Goto`. Only `vm.alloc_storage/alloc_tensor/kill_object`, `null_value` and
  `call_builtin_with_ctx` may reach codegen as ops ("CodeGenVM cannot emit this Relax operator directly" otherwise).
- Bytecode arguments: 8-bit kind (Register, Immediate, ConstIdx, FuncIdx) + 56-bit value; special registers
  `kVoidRegister`, `kVMRegister`.
- The executable (`include/tvm/runtime/vm/executable.h`): a function table of `VMFuncInfo{kind: kPackedFunc |
  kVMFunc | kVMTIRFunc, name, start/end instruction, num_args, register_file_size, param_names}`, constants, memory
  scopes, the instruction stream; serialized with magic `0xD225DE2F4214151E` and `VM_VERSION "0.14"`.
  `ex.as_text()`, `ex.as_python()`, `ex.stats()`.
- The interpreter (`vm.cc`) resolves every packed-function name once at load (kernel library first, then the global
  registry: "Cannot find ffi::Function … in either Relax VM kernel library, or in TVM runtime ffi::Function registry")
  and dispatches the 4 opcodes in `RunLoop`. With `USE_CUDA` + `USE_NVTX` builds (NVTX off by default) each VM
  function invocation, not each kernel or builtin call, is an NVTX range "RelaxVM: <func>".
- Builtins (`builtin.cc`): alloc_shape_heap, match_shape, make_shape, check_*_info, alloc_storage/alloc_tensor,
  call_tir_dyn, reshape, shape_of, copy, make_tuple, tuple_getitem, to_device, invoke_closure, call_py_func. Python
  functions registered with `tvm_ffi.register_global_func("my.f")` are callable via `R.call_packed("my.f", ...)`.
- Allocators (`src/runtime/memory/`): pooled (default; sizes rounded up to 4 KiB pages, per-size free lists, never
  shrinks; on an allocation failure it frees all cached unused buffers and retries once) or naive.
- Verified bytecode of a fused dynamic-shape function: alloc_shape_heap, check_tensor_info ×3, match_shape ×3,
  shape_func, make_shape, alloc_storage, make_shape, alloc_tensor, null_value, the kernel, match_shape (return), ret.

## Patterns and rewriting (verified)

```python
from tvm.relax.dpl import is_op, is_const, wildcard, rewrite_call, PatternMatchingRewriter
x = wildcard()
f = rewrite_call(is_op("relax.add")(x, x), lambda orig, m: R.multiply(m[x], R.const(2.0, "float32")), mod["main"])

@R.rewriter                                   # pattern and replacement with identical signatures
class ReluToMax:
    @R.function
    def pattern(a: R.Tensor(("m", "n"), "float32")):
        with R.dataflow():
            b = R.nn.relu(a)
            R.output(b)
        return b
    @R.function
    def replacement(a: R.Tensor(("m", "n"), "float32")):
        with R.dataflow():
            b = R.maximum(a, R.const(0.0, "float32"))
            R.output(b)
        return b
mod2 = ReluToMax(mod)                          # `|` composes rewriters
```
- Write `@R.rewriter` bodies inside `with R.dataflow()`: otherwise the replacement splits the caller's dataflow
  block and FuseOps can no longer fuse across it (verified: `fused_matmul_add`, `maximum`, `multiply` instead of one
  `fused_matmul_add_maximum_multiply`).
- Patterns: `is_op`, `wildcard`, `is_const`, `is_var`, `is_tuple`, `is_call_tir`, `has_dtype`, `.has_ty(T)`,
  `|`/`&`/`reject`, graph constraints `a ^ b` (used by), `a >> b` (only used by); `rewrite_bindings(ctx, fn, func)`
  for multi-binding patterns (e.g. merging Q/K/V matmuls).
- `PatternMatchingRewriter` repeats to a fixed point: a replacement that recreates the pattern loops forever without
  error. `R.linear` is sugar for `permute_dims + matmul + add`, so "matmul+add → R.linear" loops.

## BYOC and library dispatch

- Run before LegalizeOps (`docs/arch/external_library_dispatch.rst`): `FuseOpsByPattern([(name, pattern[,
  annotations, check])], bind_constants=True, annotate_codegen=True)` wraps matches in `{"Codegen": "<prefix>"}`
  around `{"Composite": "<prefix>.<pattern>"}`; `RunCodegen()` calls the global `relax.ext.<prefix>` and replaces the
  calls with `call_dps_packed(ExternFunc)`; the runtime modules ride along as the module attribute `external_mods`
  (verified up to RunCodegen).
- In-tree codegens (`src/relax/backend/contrib/`): cublas, cudnn, cutlass, hipblas, dnnl, tensorrt, nnapi, clml,
  example_npu (a template), plus codegen_c/codegen_json helpers. Partition helpers (`relax.backend.<target>.<lib>`):
  `cuda.cublas.partition_for_cublas`, `cuda.cutlass.partition_for_cutlass`, `cuda.cudnn.partition_for_cudnn`,
  `rocm.hipblas.partition_for_hipblas`, `metal.coreml.partition_for_coreml`; patterns via
  `relax.backend.pattern_registry.get_patterns_with_prefix`. On a build without them: "Codegen is not found:
  relax.ext.<name>" (verified on macOS).
- FlashInfer is not BYOC: `relax.backend.cuda.flashinfer.gen_flashinfer_{prefill,decode,mla}_module` JIT-build
  kernels that `relax.frontend.nn.llm`'s paged KV cache uses as attention backends (`src/runtime/vm/attn_backend.cc`).
- Without BYOC, `DispatchSortScan`/`DispatchSampling` pick thrust or GPU TOPI kernels for sort/topk/cumsum/sampling.

## GPUs

- `tvm.compile(mod, "metal")` → the GPU pipeline with dlight; the result is VM executable → llvm host module →
  metal kernels (`inspect_source()`); tensors on `tvm.metal()`. Verified: a dynamic MLP ran correctly for n = 1 and 33.
- The first dlight compile in a process costs ~12–40 s (the Matmul rule imports `tvm.s_tir.tensor_intrin`, parsing
  hundreds of TVMScript intrinsics); later compiles take under a second.
- **Never compile for a GPU without scheduling** (dlight or MetaSchedule): `relax_pipeline="default_build"` on metal
  compiles **without error** into host-only code (no metal module) and calling it crashes (verified). Check
  `[m.kind for m in ex.mod.imports[0].imports]` contains the device.
- CUDA (verified on sm_87, sm_90, sm_100, sm_120; **tvm-backends** example 07): `tvm.compile(mod, target)` takes the
  same GPU pipeline; a dynamic-shape MLP fused into one `fused_matmul_add_relu_kernel`, correct for n = 1 and 333.
  NVRTC sees no `Target.current()` during the Relax build (`vm_build.py` scopes only the Relax pipeline), so it
  compiles for the local GPU ("9.0.a", "10.0.a", "12.0.a") whatever `arch` the target names. CUDA graphs:
  `PassContext(config={"relax.backend.use_cuda_graph": True})`; cuBLAS/cuDNN/CUTLASS via BYOC.
- The wheel's CUDA runtime is `tvm/lib/libtvm_runtime_cuda.so`; it needs `libcudart.so.13` on the loader path, and
  `import tvm` skips it silently otherwise (`tvm.cuda(0).exist` is then False). In a Pixi/conda env set
  `LD_LIBRARY_PATH=$CONDA_PREFIX/lib` (verified; more in **tvm-backends**).

## LLM runtime, disco, distributed

- Runtime builtins MLC-LLM calls from Relax: paged KV cache `vm.builtin.paged_attention_kv_cache_create`
  (`src/runtime/vm/paged_kv_cache.cc`; reserved sequences, token capacity, prefill chunk, page size, sliding window;
  the compiled attention kernels are passed in as functions), `vm.builtin.kv_state_*`, `attention_kv_cache_*`, RNN
  state, weights (`tensor_cache.*`), sampling (`sample_top_p_from_logits`, `multinomial_from_uniform`, penalties).
- Disco (`include/tvm/runtime/disco/session.h`): a controller + SPMD workers; a `DRef` is a register id on every
  worker; collectives over NCCL/RCCL. `tvm.runtime.disco.ThreadedSession` / `ProcessSession` / `SocketSession`;
  `sess.init_ccl("nccl", *devices)`, `load_vm_module`, `broadcast`, `scatter`, `allreduce`. Relax `R.ccl.*` ops
  legalize to `call_dps_packed("runtime.disco.*")`.
- The PyPI wheels contain no NCCL code (CMake builds `src/runtime/extra/disco/nccl` only with `USE_CUDA` and
  `USE_NCCL`): `tvm.get_global_func("runtime.disco.nccl.init_ccl", allow_missing=True)` is `None` (verified), so
  `init_ccl("nccl")` and the tensor-parallel Relax paths need a source build with NCCL.
- After `import tvm`, `tvm.runtime.disco` is `None` (`tvm.runtime` loads before `libtvm_runtime_extra`; the failed
  `from . import disco` is caught; `from tvm.runtime import disco` returns that `None`). Import explicitly; on the
  macOS wheel also refresh the API table (else `AttributeError: … 'SessionThreaded'`): `import tvm.runtime.disco as
  disco; tvm_ffi.init_ffi_api("runtime.disco", "tvm.runtime.disco._ffi_api")`; a 2-worker `ThreadedSession` works.
- `relax.distributed`: `R.DTensor(shape, dtype, "mesh[0]", "S[1]")`, `R.device_mesh(...)` in
  `I.module_global_infos`, `R.dist.annotate_sharding/redistribute`; passes PropagateSharding →
  LowerGlobalViewToLocalView → LegalizeRedistribute → LowerDistIR (read in the source; not run).

## Debugging (verified)

- `mod.show()`; `relax.analysis.well_formed(mod)`; `relax.transform.LegalizeOps(enable_warning=True)` for
  unlegalized ops.
- Pass instruments: `PassContext(instruments=[tvm.ir.instrument.DumpIR("dump")])` (`000_LegalizeOps.py`, …),
  `PrintAfterAll`, `PassPrintingInstrument`, `PassTimingInstrument()` (`.render()` inside the context),
  `tvm.relax.ir.instrument.WellFormedInstrument()`.
- Runtime: `ex.as_text()`; `vm.set_instrument(fn(func, name, before_run, ret, *args) -> 0|1)` sees every VM call
  (1 = skip); `vm.time_evaluator("main", dev, number, repeat)(*args)`.

| Message (trimmed) | Cause → fix |
|---|---|
| `Program is not well-formed. If this is deliberate, consider setting check_well_formed …` | an impure call in a dataflow block or pure function → move it out, `@R.function(pure=False)` or `R.call_pure_packed` |
| `… the first input shape at dim 1 is T.int64(3) and the second input shape at dim 0 is T.int64(5), which are not broadcastable.` | FInferType rejected the op while building |
| `Check failed: input_shape[i] == reg (15 vs. 16) : ErrorContext(fn=main, loc=param[0], …)` | a runtime shape check (`loc=return`: a return annotation more specific than the body, e.g. `R.Tensor(ndim=2)` returned as `R.Tensor((3, 15))`) |
| `expect Tensor with dtype float32 but get float16` | a runtime dtype check |
| `CodeGenVM cannot emit this Relax operator directly. Run the appropriate lowering pass, …` | an op not legalized (unknown shapes like `R.Tensor(ndim=2)`): `R.match_cast` to symbolic dims |
| `The ty of Expr R.add(x, x) is missing.` | hand-built IR not normalized: use the BlockBuilder or `Normalize()` |
| `Unsupported function types ['…default']` | a missing PyTorch converter: `custom_convert_map` |
| `Codegen is not found: relax.ext.<name>` | BYOC backend not compiled in |
| `there should be no local functions in Relax VM codegen phase. Did you forget to apply LambdaLift or AttachGlobalSymbol Pass?` | a custom pipeline missing those passes |

## Pitfalls

- Plain `tvm.compile(mod, "llvm")` does not fuse: pass `relax_pipeline=relax.get_default_pipeline(target)`.
- FuseOps needs AnnotateTIROpPattern first and dataflow blocks (`ConvertToDataflow()` if absent).
- Run BYOC partitioning and custom rewrites on high-level ops, before LegalizeOps.
- Unknown shapes block legalization silently: name the dims (symbolic is fine).
- Dynamic shapes with the pooled allocator: give `tir_var_upper_bound` (torch `Dim(max=)` does) so storage is planned
  statically; it bounds only variables of the function signature, not ones bound later by `R.match_cast`.
- `from_exported_program` renames dynamic dims (`s77`): read names from `mod["main"].params[i].ty.shape`.

## Examples (each ends with OK)

`01_build_and_run` (TVMScript and BlockBuilder modules, symbolic shapes, VM runs), `02_pipeline_and_vm` (the passes
one by one, op patterns, fusion, VM bytecode, default vs fused pipeline), `03_torch_import` (ExportedProgram with a
dynamic batch, custom converters), `04_export_and_vm_runtime` (export, reload, VM instruments, compiled mode),
`05_dataflow_patterns_and_byoc` (patterns, rewriters, FuseOpsByPattern and RunCodegen), `06_metal_gpu` (the GPU
pipeline with dlight on Apple Metal, timing, the no-schedule trap; needs Metal).
