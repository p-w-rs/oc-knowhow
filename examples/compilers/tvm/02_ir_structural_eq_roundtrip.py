# env: tvm
# expect-contains: OK
# Shows TVM 0.27 IR basics and TVMScript: the unified ir.Expr/ir.Var nodes, structural equality and hashing
# (alpha-equivalence via definition regions, free vars, first-mismatch access paths), the print -> parse
# roundtrip, IRModule/GlobalVar behaviour, JSON serialization, building a PrimFunc directly with the IRBuilder
# frame stack (no parser), and the well-formedness check that rejects T.sblock outside @T.prim_func(s_tir=True).
from __future__ import annotations

import tvm
import tvm_ffi
from tvm.script import tirx as T

# --- 1. Expressions: one Var/Call/Add hierarchy for every dialect -----------------------------------------
x = tvm.tirx.Var("x", "int32")
y = tvm.tirx.Var("y", "int32")
e = x * 4 + y
print("1) tirx.Var is", type(x).__module__ + "." + type(x).__name__, "| x*4+y is",
      type(e).__module__ + "." + type(e).__name__, "with .ty =", e.ty)
assert type(x) is tvm.ir.Var and str(e.ty) == "int32"

# Free variables: different Var objects are unequal unless map_free_vars=True maps them on first sight
assert not tvm_ffi.structural_equal(x + 1, y + 1)
assert tvm_ffi.structural_equal(x + 1, y + 1, map_free_vars=True)
assert tvm_ffi.structural_equal(x + 1, x + 1)  # same Var object
print("2) x+1 vs y+1: equal =", tvm_ffi.structural_equal(x + 1, y + 1),
      "| with map_free_vars =", tvm_ffi.structural_equal(x + 1, y + 1, map_free_vars=True))


# --- 2. PrimFuncs from TVMScript: alpha-equivalence through the params def region -------------------------
def make(c: float):
    @T.prim_func(s_tir=True)
    def add_c(A: T.Buffer((8,), "float32"), B: T.Buffer((8,), "float32")):
        for i in range(8):
            with T.sblock("B"):
                vi = T.axis.spatial(8, i)
                B[vi] = A[vi] + T.float32(c)

    return add_c


f1, f2, f3 = make(1.0), make(1.0), make(2.0)
print("3) PrimFunc fields:", [fld.name for fld in type(f1).__tvm_ffi_type_info__.fields],
      "| attrs:", dict(f1.attrs), "| param type:", type(f1.params[0].ty).__name__)
assert not f1.same_as(f2)  # two parses -> distinct objects and distinct Vars/Buffers ...
assert tvm_ffi.structural_equal(f1, f2)  # ... but equal: params are a definition region (SEqHashDefPattern)
assert tvm_ffi.structural_hash(f1) == tvm_ffi.structural_hash(f2)
assert not tvm_ffi.structural_equal(f1, f3)
lhs_path, rhs_path = tvm_ffi.get_first_structural_mismatch(f1, f3)
print("4) first mismatch f1 vs f3 at:", lhs_path)
try:
    tvm.ir.assert_structural_equal(f1, f3)
    raise AssertionError("expected mismatch")
except ValueError as err:
    lines = str(err).splitlines()
    print("   assert_structural_equal ->", type(err).__name__ + ":", lines[0])
    underline = [ln for ln in lines if ln.strip().startswith("^")]
    assert underline, "expected an underlined TVMScript location"
    # show the underlined line pair from the lhs rendering
    i = lines.index(underline[0])
    print("   " + lines[i - 1].strip(), "\n   " + lines[i].strip())

# --- 3. Roundtrip: print -> parse -> structurally equal ----------------------------------------------------
text = f1.script()
print("5) f1.script():\n" + "\n".join("   | " + ln for ln in text.splitlines()))
g = tvm.script.from_source(text)
assert type(g) is tvm.tirx.PrimFunc and tvm_ffi.structural_equal(f1, g)
# s_tir=True: the parser wrapped the body in a root SBlock; the printer shows it as a comment (implicit root)
assert '# with T.sblock("root"):' in text and "T.reads(A[vi])" in text  # reads/writes were inferred

# --- 4. IRModule and GlobalVar ------------------------------------------------------------------------------
mod = tvm.IRModule({"add_one": f1, "add_two": f3})
gv = mod.get_global_var("add_one")
print("6) IRModule globals:", sorted(g.name_hint for g in mod.get_global_vars()),
      "| GlobalVar type:", type(gv).__name__)
assert mod[gv].same_as(f1) and mod["add_one"].same_as(f1)
# GlobalVar structural equality is by name_hint (custom __s_equal__), so two modules built independently match
mod_b = tvm.IRModule({"add_one": make(1.0), "add_two": make(2.0)})
assert tvm_ffi.structural_equal(mod, mod_b)
try:
    mod.get_global_var("nope")
except ValueError as err:
    print("7) missing global ->", type(err).__name__ + ":", str(err).splitlines()[0])
# Gotcha: global_symbol comes from the Python def name at parse time, not from the module key
print("   global_symbol of mod['add_one'] =", mod["add_one"].attrs["global_symbol"])
assert mod["add_one"].attrs["global_symbol"] == "add_c"
mod2 = tvm.script.from_source(mod.script())
assert tvm_ffi.structural_equal(mod, mod2)

# JSON graph serialization (tvm.ir.save_json = tvm_ffi.serialization.to_json_graph_str + version metadata).
# It needs the apache-tvm-ffi build TVM was compiled against (0.1.14.post0 for TVM 0.27.0.post1): PrimType registers
# a native __any_hash__ hook returning int64_t (tvm src/ir/type.cc), which is the hook ABI of that tvm-ffi
# (include/tvm/ffi/any.h, AnyHash::CallCustomAnyHash). tvm-ffi 0.1.15+ calls hooks as TVMFFIAny(...) noexcept, so
# with a newer tvm-ffi the serializer's node-dedup table fails on the first PrimType it meets (every scalar Expr has
# one in .ty): "Check failed: error.type_index() == TypeIndex::kTVMFFIError (4194305 vs. 67)".
js = tvm.ir.save_json(mod)
assert tvm_ffi.structural_equal(mod, tvm.ir.load_json(js))
print("8) save_json/load_json roundtrip:", len(js), "chars, structurally equal | tvm_ffi", tvm_ffi.__version__)
# TVMScript text is the other persistence format (the printer/parser roundtrip), and the one to diff and review
assert tvm_ffi.structural_equal(mod, tvm.script.from_source(mod.script()))
print("   TVMScript text roundtrip of the module: structurally equal")

# --- 5. The IRBuilder frame stack without the parser ----------------------------------------------------------
from tvm.script.ir_builder import IRBuilder  # noqa: E402
from tvm.script.ir_builder import tirx as Tb  # resolved to tvm.tirx.script.builder by the dialect registry  # noqa: E402

with IRBuilder() as ib:
    with Tb.prim_func(s_tir=True):  # PrimFuncFrame pushed on the thread-local builder's frame stack
        Tb.func_name("add_c")  # becomes the global_symbol attr, which structural equality compares
        A = Tb.arg("A", Tb.buffer((8,), "float32"))
        B = Tb.arg("B", Tb.buffer((8,), "float32"))
        with Tb.serial(0, 8) as i:  # ForFrame
            IRBuilder.name("i", i)  # only affects printing (Var names are ignored by structural equality)
            with Tb.sblock("B"):  # SBlockFrame
                vi = Tb.axis.spatial(8, i)
                IRBuilder.name("vi", vi)
                Tb.buffer_store(B, A[vi] + T.float32(1.0), [vi])
built = ib.get()  # frames finalized on exit; the outermost frame's result
print("9) IRBuilder-built PrimFunc structurally equal to the parsed one:", tvm_ffi.structural_equal(built, f1))
assert type(built) is tvm.tirx.PrimFunc and tvm_ffi.structural_equal(built, f1)

# --- 6. Well-formedness: s_tir statements are rejected in a plain (tirx) PrimFunc ---------------------------
bad_src = """
@T.prim_func
def bad(A: T.Buffer((8,), "float32")):
    for i in range(8):
        with T.sblock("B"):
            vi = T.axis.spatial(8, i)
            A[vi] = T.float32(0)
"""
try:
    tvm.script.from_source(bad_src)
    raise AssertionError("expected a well-formedness error")
except tvm.error.DiagnosticError as err:
    msg = str(err)
    print("10)", type(err).__name__ + ":", msg.splitlines()[0][:110] + " ...")
    print("    ", [ln for ln in msg.splitlines() if "verifier" in ln][0])
    assert "not well-formed" in msg and "s_tir.SBlockRealize" in msg
print("OK")
