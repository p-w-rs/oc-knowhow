---
name: tvm
description: Apache TVM 0.27 at implementation depth, the foundations every other TVM skill builds on — what TVM is and how a model or kernel flows through it (Relax → TensorIR/TIRx → codegen → runtime), the 0.27 package map and renames (tvm.tir → tvm.tirx/tvm.s_tir, tvm.arith → tvm.sym, T.block → T.sblock, NDArray → runtime.tensor, StructInfo → types, Relay/AutoTVM/Ansor removed), tvm-ffi (the C ABI: TVMFFIAny, objects and type indices, packed functions, the global registry, reflection, structural equality and hashing, the Python Cython binding, and the apache-tvm-ffi version pin), the IR core (Expr, Var, Call, GlobalVar, IRModule, function attributes, types), the pass infrastructure (module/function passes, PassContext, gating, instruments, IR dumps, config keys), tvm.sym integer analysis (Analyzer, simplifiers, bounds, iterator affine maps), TVMScript (parser, IRBuilder, printer, round trips), what tvm.compile does, and a debugging checklist. Load before writing, reading, debugging or explaining any TVM code; tvm-tensorir, tvm-tirx, tvm-relax and tvm-backends go deeper.
---

# Apache TVM 0.27: foundations (tvm-ffi, IR, passes, tvm.sym, TVMScript)

Pinned and validated: PyPI `apache-tvm` **0.27.0.post1** (Nov 2026) with **`apache-tvm-ffi==0.1.14.post0`**, the
build TVM was compiled against. "(verified)" = run at these pins on macOS arm64 (CPU and Metal); the examples of all
five TVM skills also passed on Linux with CUDA kernels compiled by NVRTC: x86-64 with an RTX PRO 2000 Blackwell
laptop GPU and an RTX PRO 6000 Blackwell (sm_120), an H100 (sm_90; a 4-GPU NVLink machine) and a B200 (sm_100), and a
Jetson AGX Orin (aarch64, sm_87, CUDA 13.2). Other CUDA statements are from the source. Library ids: `tvm-source`
(docs incl. `docs/arch`, C++ `include/` + `src/`, Python `python/tvm`, the repository's agent skills `.agents/skills`),
`tvm-ffi-source` (the ABI and its docs), papers `arxiv-1802-04799` (TVM, 2018; dated), `arxiv-2207-04296` (TensorIR),
`arxiv-2205-13603` (MetaSchedule), `arxiv-2311-02103` (Relax). Related: **tvm-tensorir** (schedules, MetaSchedule,
dlight), **tvm-tirx** (TIRx, lowering, the tile language, native CUDA), **tvm-relax** (graph IR, frontends, VM),
**tvm-backends** (targets, codegen, runtime, export, RPC), **tensor-compilers** (vs tinygrad, XLA, IREE).

## Ground truth first

- Versions and what this build can do (verified):
  `python -c "import tvm, tvm_ffi; print(tvm.__version__, tvm_ffi.__version__)"` → `0.27.0.post1 0.1.14.post0`;
  `tvm.runtime.enabled("llvm"|"cuda"|"metal"|"rocm"|"vulkan"|"opencl")`, `tvm.<device>(0).exist`,
  `tvm.get_global_func(name, allow_missing=True)` (e.g. `target.build.<kind>`, `runtime.disco.nccl.init_ccl`).
- **Never check build support with `tvm.support.libinfo()`**: a pure-Python stub (`python/tvm/support/libinfo.py`;
  the native `support.GetLibInfo` is gone) with fixed answers on every machine: `USE_CUDA`/`USE_LLVM`/`USE_NCCL`/
  `USE_NVTX` "ON" (overridable by `TVM_USE_*` env vars), `USE_METAL`/`USE_VULKAN`/`USE_ROCM`/… "OFF" (verified:
  `USE_METAL` OFF on a Mac whose wheel runs Metal). `tvm.testing.env`'s `build_flag_enabled`/`has_nccl` inherit them.
- **CUDA with the Linux wheel** (verified): `tvm/lib/libtvm_runtime_cuda.so` links `libcudart.so.13` with only
  `$ORIGIN` as search path; `import tvm` loads it inside `try: … except (OSError, FileNotFoundError, RuntimeError):
  pass` (`python/tvm/backend/cuda/__init__.py`), so without a CUDA 13 runtime on the loader path (e.g. a CUDA 12.8
  container on a B200) CUDA silently disappears: `tvm.runtime.enabled("cuda")` and `tvm.cuda(0).exist` are False.
  Fix: `LD_LIBRARY_PATH=$CONDA_PREFIX/lib` with conda's `cuda-cudart`, or `ctypes.CDLL(<libcudart.so.13>,
  mode=ctypes.RTLD_GLOBAL)` (or a CUDA PyTorch import) before `import tvm`. NVRTC needs `cuda-bindings`; headers come
  from `CUDA_PATH`, else the `nvcc` on `PATH`, else `/usr/local/cuda` (`find_cuda_path`, `python/tvm/support/nvcc.py`):
  set `CUDA_PATH=$CONDA_PREFIX` in conda/Pixi. `Target("cuda")` auto-detects `sm_90a` (H100), `sm_100a` (B200),
  `sm_120a` (RTX Blackwell); `Target.from_device(tvm.cuda())` gives plain `sm_90`/`sm_100`/`sm_120` (see tvm-tensorir).
- **No NCCL in the wheels** (verified): `tvm.get_global_func("runtime.disco.nccl.init_ccl", allow_missing=True)` is
  None (CMake builds `src/runtime/extra/disco/nccl` only when NCCL is found), so disco `init_ccl("nccl")` needs a
  source build with NCCL. After `import tvm`, `tvm.runtime.disco` is None (imported before `libtvm_runtime_extra`
  loads; the error is caught): `import tvm.runtime.disco` then works; `from tvm.runtime import disco` gives None.
- **Pin apache-tvm-ffi to 0.1.14.post0** (or .post1) with TVM 0.27.0.post1. The TVM wheel only requires
  `apache-tvm-ffi>=0.1.14.post0`, so installers pick the newest, and from **0.1.15 on** IR serialization breaks:
  `tvm.ir.save_json`, pickling IR, `sch.tensorize`, `trace.as_json()` after `transform_layout`, `ms.tune_tir`, the
  JSON database, `LocalBuilder` and the XGBoost cost model all fail with
  `InternalError: Check failed: error.type_index() == TypeIndex::kTVMFFIError (4194305 vs. 67)` (verified with
  0.1.15, 0.1.15.post2 and 0.1.16). Why: TVM registers PrimType's `__any_hash__`/`__any_equal__` hooks as plain
  `int64_t (*)(const Any&)` / `bool (*)(const Any&, const Any&)` (`src/ir/type.cc`), which is exactly how tvm-ffi
  0.1.14 calls them (`include/tvm/ffi/any.h`, `AnyHash::CallCustomAnyHash`, `AnyEqual::CallCustomAnyEqual`); 0.1.15
  calls hooks as `TVMFFIAny (...) noexcept` and treats the returned int64 as a type index (0x400001 = PackDataTypeKey
  of int64). TVM's `3rdparty/tvm-ffi` submodule at the release tag is commit `daf594d` = tvm-ffi tag `v0.1.14-post0`.
- Most TVM material online and in model memory describes ≤ 0.20 (Relay, AutoTVM, `tvm.tir`, `te.create_schedule`):
  check the renames table first. When docs and code disagree, the code wins (stale docs: "Known issues").
- Find anything by name in `tvm-source`: `python/tvm/<pkg>`, `src/<pkg>`, `include/tvm/<pkg>`. Live registry:
  `tvm_ffi.registry.list_global_func_names()` (≈ 2080 after `import tvm`; verified),
  `tvm_ffi.get_global_func_metadata(name)`; config keys: `tvm.transform.PassContext.list_configs()`.

## Mental model

Everything is a **tvm-ffi Object** (refcounted, type-indexed, reflected) passed through one **packed C calling
convention**. IR is a graph of such objects: `ir.Expr` nodes (shared by Relax and TIR), `ir.Type`s, functions
(`relax.Function`, `tirx.PrimFunc`) in an **IRModule**. Compilation is `IRModule → IRModule` **passes** under a
**PassContext**, then per-target **codegen** (`target.build.<kind>`) into a runtime **Module**. **`tvm.sym`** answers
integer questions (bounds, divisibility, simplification, affine iterator maps) for all of it. **TVMScript** is the
text form: print with `.script()`, parse with `tvm.script.from_source`, structurally equal after a round trip.

Why TVM is built this way (TVM, TensorIR and Relax papers; `docs/arch`): separate *what* to compute from *how* (the
schedule idea from Halide), make the schedule space explicit and searchable (MetaSchedule over TensorIR traces),
keep one IR family across graph and kernel levels so passes can cross the boundary (Relax calls PrimFuncs with
`call_tir`), and compile ahead of time to a small runtime that also runs on phones and in browsers.

## Package map (0.27)

| Package | Role | Skill |
|---|---|---|
| `tvm_ffi` (wheel `apache-tvm-ffi`) | ABI, Object, Any, Function, registry, containers, Tensor/DLPack, Module, reflection, structural eq/hash | here |
| `tvm.ir` (`tvm.transform` = `tvm.ir.transform`) | Expr, Type, Var, GlobalVar, Call, Op, IRModule, attrs, spans, pass infrastructure, instruments | here |
| `tvm.sym` (was `tvm.arith`) | Analyzer, simplifiers, integer sets, iterator affine maps | here |
| `tvm.script` | TVMScript parser, IRBuilder, printer; dialects register themselves | here |
| `tvm.tirx` | PrimFunc, Buffer, Stmt, layouts, lowering passes, `tirx.build`, TIR pipelines, the TIRx script dialect | tvm-tirx |
| `tvm.s_tir` | schedulable TensorIR (SBlocks), `s_tir.schedule`, `s_tir.meta_schedule`, `s_tir.dlight`, the `s_tir` pipeline | tvm-tensorir |
| `tvm.te`, `tvm.topi` | compute definitions (`te.compute`, `te.create_prim_func`; no TE schedules) and the operator library | tvm-tensorir, tvm-relax |
| `tvm.relax` | graph IR, frontends (torch, ONNX, TFLite, nn, StableHLO), passes, pipelines, `relax.build`, `VirtualMachine` | tvm-relax |
| `tvm.target`, `tvm.backend.<cuda,metal,rocm,opencl,vulkan,webgpu,hexagon,adreno,trn>` | targets, code generators, backend passes; backends autoloaded (`TVM_DEVICE_BACKEND_AUTOLOAD=0` disables) | tvm-backends |
| `tvm.runtime` | `Tensor`/`tensor()`, `Device`, `Module`, `Executable`, `vm`, `disco` (import it explicitly, see above) | tvm-backends |
| `tvm.driver` | `tvm.compile` (and the deprecated `tvm.build`) | here |

Model flow: frontend → Relax IRModule → Relax passes (legalize to PrimFuncs through TOPI/TE, fuse, schedule with
dlight or MetaSchedule) → TIR lowering (`s_tir` pipeline: SBlocks → loops and buffers; `tirx` pipeline for TIRx
kernels) → `SplitHostDevice` → `target.build.<kind>` per target → host `Module` with imported device modules → Relax
VM `Executable`.

## What `tvm.compile` does (verified; `python/tvm/driver/build_module.py`)

1. The module contains a `relax.Function` → `tvm.relax.build(mod, target, relax_pipeline=..., tir_pipeline=...)` →
   a VM executable; run with `vm = tvm.relax.VirtualMachine(ex, dev); vm["main"](...)`.
2. Otherwise → `tvm.runtime.Executable(tvm.tirx.build(mod, target, pipeline=tir_pipeline))`; call
   `ex["fname"](...)`; `ex.mod` is the host module (`ex.mod.inspect_source()` = LLVM IR for `llvm`).

`tvm.tirx.build` (`python/tvm/tirx/build.py`): the target comes from the argument, `Target.current()`, a function
attribute or `llvm`; the host is `target.host`, or the target itself for CPUs, else `llvm` (or `c`); `BindTarget`;
the TIR pipeline is chosen **by name** (`"default"` → `"s_tir"`; registered: `adreno, default, s_tir, tirx, trn`);
`split_host_device_mods`; host finalization (`LowerTVMBuiltin`, `LowerIntrin`) and device finalization
(`LowerWarpMemory`, `StmtSimplify`, `LowerIntrin`); `target.build.<kind>`; device modules imported into the host
module. Code generators at the pin: `c, cuda, cuda_host, hexagon, llvm, metal, nvptx, opencl, rocm, trn, webgpu`
(verified). A tiny s_tir PrimFunc goes through 59 pass invocations (verified with an instrument, example 05).

- Pass `tir_pipeline` as a **string**: a Pass object hits `assert isinstance(pipeline, str)` despite the type hint.
  Custom: `tvm.tirx.compilation_pipeline.register_tir_pipeline(name, factory)`; `factory()` returns `(pipeline_pass,
  finalize_host, finalize_device)`, the last two zero-argument callables that return a Pass.
- `@T.prim_func(s_tir=True)` functions need the `s_tir` pipeline: `tir_pipeline="tirx"` →
  `InternalError: Failed to lower the TIRx program` (verified).
- Runtime function names are `global_symbol`s (the Python def name), not IRModule keys: `ex["my_key"]` →
  `AttributeError: Module has no function 'my_key'` (verified).
- Relax with `relax_pipeline="default"` (`relax/vm_build.py`): GPU targets get `relax.get_default_pipeline(target)`
  (fusion, dlight); CPU targets get the generic `default_build` pipeline, which does **not** fuse (fusion can drop
  side-effecting `call_pure_packed` calls). Fused CPU kernels: `relax_pipeline=relax.get_default_pipeline(target)`
  (FuseOps + FuseTIR; verified: `add`, `multiply`, `relu` → `fused_add_multiply_relu`) or your own (see tvm-relax).

## Renames: recognise and update pre-0.27 code (all checked at the pin)

| Old | 0.27 |
|---|---|
| `tvm.tir`, `from tvm import tir` | `tvm.tirx` (IR, PrimFunc, lowering) + `tvm.s_tir` (schedulable TIR, schedules); `import tvm.tir` fails |
| `from tvm.script import tir as T`, `T.block(...)` | `from tvm.script import tirx as T`; `T.sblock(...)` inside `@T.prim_func(s_tir=True)` |
| `tvm.tir.Schedule`, `tvm.meta_schedule`, `tvm.dlight` | `tvm.s_tir.Schedule`, `tvm.s_tir.meta_schedule`, `tvm.s_tir.dlight` |
| `sch.get_block`, `BlockRV` | `sch.get_sblock`, `SBlockRV` |
| `tvm.arith.Analyzer`, `tvm::arith` | `tvm.sym.Analyzer`, `tvm::sym` |
| `tvm.nd.array(a, dev)`, `NDArray` | `tvm.runtime.tensor(a, dev)` → `tvm.runtime.Tensor` (a `tvm_ffi` Tensor) |
| `tvm.relay`, `tvm.auto_scheduler`, `tvm.autotvm`, `tvm.contrib.msc` | removed: Relax and `s_tir.meta_schedule` |
| `tvm.build(...)`, `tvm.lower(...)` | `tvm.compile(...)`; `tvm.build` warns and returns a bare Module; `tvm.lower` is gone |
| `te.create_schedule`, `s[C].split` | gone: `te.create_prim_func([...])`, then an `s_tir` Schedule |
| `tvm.ir.structural_equal/structural_hash` | `tvm_ffi.structural_equal/structural_hash` (`tvm.ir.assert_structural_equal` remains) |
| `tvm._ffi`, `tvm.runtime.PackedFunc`, `register_func` | `import tvm_ffi`: `tvm_ffi.Function`, `register_global_func`, `register_object` |
| `relax.TensorStructInfo`, `expr.struct_info` | types on `expr.ty`: `relax.TensorType`, `ShapeType`, … |
| separate `tir::Var`/`relax::Var`, `PrimExprNode` | one `ir.Var`; `PrimExpr` = any Expr whose `ty` is a `PrimType` (`include/tvm/ir/base_expr.h`) |
| `PrimFunc.buffer_map` | gone: parameters are Vars typed `tirx.BufferType` |
| config `tir.disable_vectorize`, … | `tirx.disable_vectorize`, `tirx.disable_cse_tir`, … (`tir.*` keys are rejected) |
| target strings `"llvm -mcpu=apple-m2"`, `"cuda -arch=sm_90a"` | dicts: `Target({"kind": "llvm", "mcpu": "apple-m2"})`, `Target({"kind": "cuda", "arch": "sm_90a"})` |
| C++ TIR `StmtExprMutator::VisitExpr_(const AddNode*)` | `tvm::ExprMutator::Mutate_(const prim::AddNode*, InplaceMode)` → `UnchangedOr<T>` (`include/tvm/ir/expr_functor.h`; statements: `tirx::StmtExprMutator`); visitors `Visit_` → `Optional<VisitInterrupt>`; Relax's `ExprMutator` keeps `VisitExpr_` |
| the "Unity" branch | is main TVM |

## tvm-ffi: the layer under everything (`tvm-ffi-source`)

- Why separate: a stable, framework-neutral C ABI so kernel libraries and DSLs ship one wheel across frameworks and
  Python versions (README). Versions `0.X.Y`: an X bump breaks the C ABI; the hook change above shows that Y bumps can
  still break a compiled consumer.
- **Values**: `TVMFFIAny` is 16 bytes: `int32 type_index`, a 4-byte pad (or small-string length), an 8-byte payload
  (`include/tvm/ffi/c_api.h`). Type indices: POD 0–13 (None, Int, Bool, Float, OpaquePtr, DataType, Device,
  DLTensorPtr, RawStr, ByteArrayPtr, ObjectRValueRef, SmallStr, SmallBytes, Unchanged); static objects from 64 (Object
  64, Str, Bytes, **Error 67**, Function 68, Shape, Tensor 70, Array 71, Map 72, Module, OpaquePyObject, List 75, Dict
  76, VisitInterrupt 77, BigInt 78); dynamic types from 128 (all TVM IR nodes). `AnyView` borrows, `Any` owns; call
  arguments are views, the result an owning Any the caller zero-initializes.
- **Objects**: a 24-byte header `{u64 combined_ref_count (strong low 32 / weak high 32), i32 type_index, pad,
  deleter(self, flags)}`; intrusive refcounting. Declare C++ types with
  `TVM_FFI_DECLARE_OBJECT_INFO[_FINAL]("key", Node, Parent)` and references with
  `TVM_FFI_DEFINE_OBJECT_REF_METHODS_[NOT]NULLABLE` (`include/tvm/ffi/object.h`). Subclass checks are O(1): a final
  type compares one index; others test the reserved `_type_child_slots` range, then (if
  `_type_child_slots_can_overflow`) look up `type_ancestors[depth]` in the type table.
- **Functions**: one signature `int (*)(void* handle, const TVMFFIAny* args, int32_t num_args, TVMFFIAny* result)`
  returning 0, or -1 with the error in thread-local storage, so generated code just propagates return codes.
  A function cell holds `safe_call` (across ABIs) and `cpp_call` (same library, may throw). Python ↔ C++ calls cost
  about a microsecond, C++ ↔ C++ tens of nanoseconds (`docs/concepts/func_module.rst`).
- **Registry**: name → Function (register at init; no lock). Duplicates raise `RuntimeError: Global Function
  \`demo.f\` is already registered` (verified). C++: `TVM_FFI_STATIC_INIT_BLOCK() { refl::GlobalDef().def("ns.name",
  fn); }`. Python: `@tvm_ffi.register_global_func("ns.name")`, `tvm_ffi.get_global_func(name, allow_missing=False)`,
  `remove_global_func`, `init_ffi_api("ns", __name__)` (fills a module's `_ffi_api`).
- **Python binding** (Cython, `python/tvm_ffi/cython/function.pxi`): arguments converted per Python type (bool before
  int; list/tuple → `ffi.Array`, dict → `ffi.Map`, callables → `ffi.Function`, anything else → an opaque PyObject).
  Python callbacks re-acquire the GIL; exceptions cross both ways and keep their type (verified).
- **Classes**: `register_object("key")` only binds a Python class to an existing C++ type (`ValueError: Cannot find
  object type index for <key>` otherwise; verified); `@tvm_ffi.dataclasses.py_class("key")` defines a new ffi type
  from Python.
- **Reflection** drives repr, structural equality and hashing, and serialization:
  `refl::ObjectDef<T>().def_ro/def_rw/def/def_static` (`include/tvm/ffi/reflection/registry.h`). Structural kinds per
  type (`c_api.h`): tree, const-tree, DAG, free var (bound in "def" regions), unique instance. Python `==` is identity
  (`same_as`) on plain ffi objects, recursive on containers (`Array`, `Map`, …), and on PrimExprs builds an `EqualOp`
  (truthy only if identical): use `tvm_ffi.structural_equal(a, b, map_free_vars=False)` / `structural_hash`.
- Serialization: `tvm.ir.save_json(obj)` = `tvm_ffi.serialization.to_json_graph_str` + `{"tvm_version": …}`
  metadata; `tvm.ir.load_json` runs `upgrade_json` first. Pickling IR uses the same JSON graph (`Object.__getstate__`)
  without `tvm_version` and the upgrade: prefer `save_json` for files that must outlive a TVM version.

## IR core (`tvm.ir`; `include/tvm/ir/`)

- `ExprNode` (`"ir.Expr"`) has `span` (ignored by structural equality) and `ty` (`Type::Missing()` until inferred).
  `PrimExpr` is a typed view, not a node class. One `Var` (`"ir.Var"`, name ignored by equality, free-var kind) for
  every dialect. One `Call{op, args, attrs, ty_args}`. `GlobalVar` is a free-var kind identified by `name_hint`: in
  IRModules functions match by name, but standalone `GlobalVar("a")`s are unequal unless `map_free_vars=True`
  (verified). C++ `Expr` deletes `==`: say identity (`same_as`) or structure explicitly.
- `IRModule{functions: Map<GlobalVar, BaseFunc>, source_map, attrs, global_infos}`; a missing name raises
  `ValueError: Cannot find global var "x" in the Module` (verified).
- `BaseFunc.attrs` (`include/tvm/ir/function.h`): `global_symbol` (external linkage and the runtime name),
  `calling_conv` (0 default, 1 packed, 2 device kernel launch), `target`, `s_tir`, `num_inputs`. Functions without
  `global_symbol` are internal and may be renamed or removed.
- Types: `PrimType(dtype)`, `PointerType`, `TupleType`, `FuncType`, `StringType`, `OpaqueType`; Relax adds
  `relax.TensorType{shape, vdevice, dtype, ndim}`, `ShapeType`, `AnyType` (alias `ObjectType`), `PackedFuncType`, its
  own `FuncType`, and `relax.distributed.DTensorType`.
- No `DiagnosticContext` any more: errors are tvm-ffi errors, mapped to Python classes in `tvm/error.py`
  (`InternalError`, `DiagnosticError`, `OpNotImplemented`, …).

## Pass infrastructure (`src/ir/transform.cc`, `python/tvm/ir/transform.py`)

```python
@tvm.ir.transform.module_pass(opt_level=1, name="MyModulePass")      # (mod, ctx) -> mod; may add or remove functions
def my_pass(mod, ctx): return mod.with_attr("touched", True)          # return a new module, never mutate the input

@tvm.tirx.transform.prim_func_pass(opt_level=0, name="MyFuncPass")    # (func, mod, ctx) -> func, per PrimFunc
def my_fpass(f, mod, ctx): return f.with_attr("tag", 1)

seq = tvm.transform.Sequential([my_pass, my_fpass, tvm.tirx.transform.StmtSimplify()], name="MyPipe")
with tvm.transform.PassContext(opt_level=3, disabled_pass=[...], required_pass=[...],
                               instruments=[...], config={"tirx.disable_vectorize": True}):
    mod = seq(mod)
```
- Relax passes: `tvm.relax.transform.function_pass` / `dataflowblock_pass`.
- Gating: disabled > required > `ctx.opt_level >= pass.opt_level`, and **only `Sequential` checks it**: calling
  `pass(mod)` directly always runs (verified). `PassContext()` defaults to `opt_level=2` (skips `opt_level=3` passes).
  `Sequential` runs in list order, each `required` name first (global `transform.<name>`); no dependency resolution.
- Every pass call goes through the instruments: `should_run` (not consulted for required passes),
  `run_before_pass`, the body, `run_after_pass`; `enter_pass_ctx`/`exit_pass_ctx` on `with`. For
  `Sequential([P1, P2])` with P2 gated off the events are `enter_ctx, before:Seq, before:P1, after:P1, after:Seq,
  exit_ctx` (verified).
- IR between passes (`python/tvm/ir/instrument.py`): `PrintBeforeAll()`, `PrintAfterAll()`,
  `PassPrintingInstrument(before_names, after_names)`, `DumpIR(dir)` (files `000_<pass>.py`, … with `mod.script()`;
  verified), `PassTimingInstrument()` (`.render()` inside the context), or a custom `@pass_instrument` class recording
  `info.name` (example 04). `tvm.transform.PrintIR("header")` is a pass that logs the module.
- Config keys must be registered in C++ (`TVM_REGISTER_PASS_CONFIG_OPTION`); unknown keys raise `AttributeError:
  Invalid config option '<k>' candidates are: …` (verified).
- `config={"testing.immutable_module": True}` hashes the module before and after each pass and aborts with
  "Immutable module has been modified in pass: <name>" when a pass mutated its input: use it on new C++ passes. C++
  pass errors that carry an access path print "Error in pass: <name>" and the TVMScript location underlined.

## `tvm.sym`: integer analysis (`include/tvm/sym/`, `src/sym/`)

```python
a = tvm.sym.Analyzer()
a.bind(i, tvm.ir.Range(0, 8)); a.bind(j, tvm.ir.Range(0, 4))
a.simplify((i * 4 + j) // 4)        # -> i
a.const_int_bound(i * 4 + j)        # -> [0, 31]
a.modular_set(i * 4 + 2)            # coeff 4, base 2
with a.constraint_scope(n > 5): a.can_prove(n > 2)    # True inside the scope, False after
a.can_prove(i < n, tvm.sym.ProofStrength.SYMBOLIC_BOUND)
```
- Sub-analyzers: `const_int_bound`, `modular_set`, `rewrite_simplify`, `canonical_simplify`, `int_set`,
  `transitive_comparisons`, and a Z3 prover compiled into the wheel (`a.is_z3_enabled` → True; used only at
  `SYMBOLIC_BOUND`). All verified. Z3 helpers: `get_smtlib2(expr)` (what is sent), `set_z3_timeout_ms`,
  `set_z3_rlimit`, `get_z3_stats`.
- The Analyzer is an ffi object: assignment shares state; `a.clone()` deep-copies (not inside a constraint scope).
  Pass one Analyzer through a whole pass (it caches).
- `simplify(e, steps=2)` = canonical → rewrite → canonical (`src/sym/analyzer.cc`; `analyzer.h` and the Python
  docstring say otherwise). Rewrite = ordered pattern rules per node type (`TVM_TRY_REWRITE(src, res)` with `PVar`
  templates, `src/sym/rewrite_simplify.cc`, `pattern_match.h`); canonical = sums of `((x % upper) / lower) * scale`
  splits, merging `(x/(c*s))*s + (x%(c*s))/c → x/c`: `canonical_simplify((x//6)*6 + ((x%6)//3)*3)` → `x // 3 * 3`,
  which rewrite alone leaves (verified).
- `truncdiv` simplifies only with a non-negativity proof; `floordiv`/`floormod` (TVMScript `//`, `%`) always.
- Transitive facts: `try_compare(n, k)` finds `LT` from `n < m, m < k`, but `can_prove(n < k)` needs
  `a.enabled_extensions = tvm.sym.Extension.TransitivelyProveInequalities`. `a.set_maximum_rewrite_steps(n)` guards
  runaway simplification (raises InternalError).
- **Iterator affine maps** (`include/tvm/sym/iter_affine_map.h`): `IterMark{source, extent}`,
  `IterSplitExpr = floormod(floordiv(source, lower_factor), extent) * scale`, `IterSumExpr = sum(args) + base`.
  `tvm.sym.detect_iter_map(indices, {var: Range}, predicate=True, check_level="surjective"|"bijective"|"nocheck")`
  → `IterMapResult{indices, errors, padding_predicate}`; empty `indices` = failure, read `errors` (holes →
  `Could not normalize iterators`; an unused input under bijective → `Index mapping does not form a bijective
  transform.`; `i+j` is surjective but not bijective). `inverse_affine_iter_map(res.indices, outs)` inverts a bijective
  map. TensorIR's "affine binding" (`IsAffineBinding`, `src/s_tir/schedule/analysis/analysis.cc`) = a surjective
  DetectIterMap of the iter values under the predicate whose first split of each index has scale 1.

## TVMScript (`python/tvm/script/`, `src/script/`)

- `tvm.script` is a dialect registry: `from tvm.script import ir as I, tirx as T, relax as R` (`tirx` →
  `tvm.tirx.script`, `relax` → `tvm.relax.script`).
- Parsing: Python AST → doc AST → a parser dispatching on (dialect token, node type) → IRBuilder frames →
  `builder.get()` → well-formedness checks (`parser/core/entry.py`: `relax.analysis.check_well_formed`,
  `s_tir.analysis.verify_well_formed`, `tirx.analysis.verify_tirx_well_formed`; call them on IR built without the
  parser). Decorator keywords read from the source text: `private`, `s_tir`, `persistent`; `check_well_formed` works
  only as a Python argument (a running decorator, or `tvm.script.from_source(src, check_well_formed=False)`).
- `@T.prim_func(s_tir=True)`: SBlocks allowed, an implicit root SBlock (printed as `# with T.sblock("root"):`),
  `T.reads/T.writes` inferred. A plain `@T.prim_func` is TIRx; using `T.sblock` there fails with `DiagnosticError:
  … Program is not well-formed … TIR verifier does not support statement s_tir.SBlockRealize` (verified).
- IRBuilder without the parser (verified; structurally equal to the parsed function when `func_name` matches):
  ```python
  from tvm.script.ir_builder import IRBuilder, tirx as Tb  # frames; tvm.script.tirx.prim_func is the parser decorator
  with IRBuilder() as ib:                                  # thread-local frame stack; frames finalize on exit
      with Tb.prim_func(s_tir=True):
          Tb.func_name("f")                                # becomes global_symbol
          A = Tb.arg("A", Tb.buffer((8,), "float32"))
          ...                                              # Tb.serial, Tb.sblock, Tb.axis.spatial, Tb.buffer_store
  f = ib.get()
  ```
- Printing: `obj.script(show_meta=False, print_line_numbers=False, syntax_sugar=True, path_to_underline=[...])`; C++
  `IRDocsifier` dispatches (token, type) → Doc tree → Python text. `tvm.script.from_source(mod.script())` is
  structurally equal to `mod` (verified). TVMScript is the format to diff and review; `save_json` the exact one.
- Diffing IR: `tvm.ir.assert_structural_equal(a, b)` raises `ValueError: StructuralEqual check failed, caused by lhs
  at <access path>` with the node underlined; `tvm_ffi.get_first_structural_mismatch(a, b)` gives the paths. Free
  variables: `x+1` vs `y+1` are unequal unless `map_free_vars=True` (verified).

## Known issues at the pin

- Environment (see "Ground truth first"): tvm-ffi ≥ 0.1.15 breaks serialization; `libinfo()`/`tvm.testing.env` flags
  are a stub; no NCCL in the wheels; `tvm.runtime.disco` None after `import tvm`; no CUDA 13 runtime: CUDA silently off.
- `tir.*` config keys read by `compilation_pipeline.py` are not registered, so the `tirx` pipeline (TIRx kernels)
  cannot turn off vectorization or CSE; `tirx.disable_vectorize`/`tirx.disable_cse_tir` only reach the `s_tir` one.
- `tirx.build` rejects Pass objects for `pipeline` (an assert) despite the type hint.
- `docs/arch/tvmscript.rst` paths and "struct info" wording are stale; `analyzer.h` and the Python docstring of
  `Analyzer.simplify` document the wrong order.

## Debugging checklist

1. Versions and module existence first (`import tvm.tir` failing means you are reading old material); check
   `tvm_ffi.__version__` is 0.1.14.post0 before chasing a `kTVMFFIError (… vs. 67)` crash; on Linux check
   `tvm.runtime.enabled("cuda")` before chasing a missing GPU (CUDA 13 runtime on the loader path).
2. Print IR: `mod.script()` / `mod.show()`; between passes: `DumpIR(dir)` or `PrintAfterAll()` in a PassContext.
3. Which passes ran and how long: a custom `@pass_instrument` recording `info.name`; `PassTimingInstrument`.
4. Structural diffs: `tvm.ir.assert_structural_equal` (underlined location) instead of comparing printed text.
5. Integer facts: a `tvm.sym.Analyzer` with the loop ranges bound, then `simplify` / `can_prove` /
   `detect_iter_map` and read `errors`.
6. Registry: `tvm_ffi.get_global_func(name, allow_missing=True)`, `list_global_func_names()`,
   `get_global_func_metadata(name)`.
7. `TVM_BACKTRACE=1` restores the full traceback of an uncaught `DiagnosticError` (TVM's excepthook otherwise prints
   only a note); C++ frames in tvm-ffi errors are capped by `TVM_TRACEBACK_LIMIT` (default 512).

## Examples (each ends with OK)

`01_ffi_objects_functions` (registry, Python ↔ C++ calls, errors across the boundary, ffi classes from Python),
`02_ir_structural_eq_roundtrip` (one Var/Call hierarchy, structural equality and first mismatch, TVMScript and JSON
round trips, the IRBuilder, well-formedness), `03_sym_analyzer_itermap` (bounds, simplifiers, proofs, constraint
scopes, iterator maps and their inverse), `04_pass_infra_instruments` (writing passes, gating, instruments, DumpIR,
timing), `05_compile_run` (what `tvm.compile` runs, pipelines and code generators, calling the result).
