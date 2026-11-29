# env: tvm
# expect-contains: OK
# Shows the tvm-ffi mechanisms under TVM 0.27: the global function registry (Python -> C++ -> Python callbacks),
# Any conversion of Python values (list -> ffi.Array, dict -> ffi.Map, callable -> ffi.Function), the type table
# (type keys/indices, child slots), Python-defined ffi classes (py_class) and structural equality, and errors
# crossing the C++/Python boundary in both directions.
from __future__ import annotations

import tvm  # noqa: F401  (loads libtvm: registers ir.*, sym.* types and functions)
import tvm_ffi
from tvm_ffi import core
from tvm_ffi.dataclasses import py_class

print("tvm_ffi", tvm_ffi.__version__, "| tvm", tvm.__version__)

# --- 1. Global registry: register a Python function, look it up, call it from C++ -------------------------
calls = []


@tvm_ffi.register_global_func("demo.scale_and_sum")
def scale_and_sum(xs, factor):
    # xs arrives as an ffi.Array (Python list converted at the boundary), factor as int
    calls.append(type(xs).__name__)
    return sum(int(x) * factor for x in xs)


f = tvm_ffi.get_global_func("demo.scale_and_sum")
assert isinstance(f, tvm_ffi.Function)
assert f([1, 2, 3], 10) == 60
print("1) registry: demo.scale_and_sum([1,2,3], 10) ->", f([1, 2, 3], 10), "| arg type seen in Python:", calls[0])
assert calls[0] == "Array"

# 'testing.apply' is a C++ packed function (tvm-ffi src/ffi/testing/testing.cc TestApply) that calls its first
# argument with the remaining ones: Python -> C++ -> Python callback -> back.
apply = tvm_ffi.get_global_func("testing.apply")
assert apply(lambda a, b: a * b, 6, 7) == 42
assert apply(f, [4, 5], 2) == 18
print("2) C++ testing.apply calling a Python lambda:", apply(lambda a, b: a * b, 6, 7))

# Duplicate registration without override is rejected by the C++ GlobalFunctionTable
try:
    tvm_ffi.register_global_func("demo.scale_and_sum", lambda: 0)
    raise AssertionError("expected duplicate registration to fail")
except RuntimeError as err:
    msg = str(err).splitlines()[0]
    print("3) duplicate registration ->", type(err).__name__ + ":", msg)
    assert "already registered" in msg
tvm_ffi.register_global_func("demo.scale_and_sum", lambda xs, k: -1, override=True)
assert tvm_ffi.get_global_func("demo.scale_and_sum")([1], 1) == -1
tvm_ffi.remove_global_func("demo.scale_and_sum")
assert tvm_ffi.get_global_func("demo.scale_and_sum", allow_missing=True) is None

# TVM's own C++ functions are in the same registry (registered by TVM_FFI_STATIC_INIT_BLOCK when libtvm loads)
names = tvm_ffi.registry.list_global_func_names()
n_tvm = {p: sum(1 for n in names if n.startswith(p + ".")) for p in ("ffi", "ir", "sym", "transform", "tirx", "relax")}
print("4) registry size:", len(names), "| by prefix:", n_tvm)
assert n_tvm["sym"] > 10 and n_tvm["transform"] > 5

# --- 2. Any conversion: Python containers and callables become ffi objects ------------------------------
echo = tvm_ffi.get_global_func("testing.echo")  # C++ returns args[0] unchanged
arr = echo([1, "two", 3.0])
mp = echo({"a": 1, "b": [2, 3]})
fn = echo(lambda x: x + 1)
print("5) echo(list) ->", type(arr).__name__, list(arr), "| echo(dict) ->", type(mp).__name__,
      "| echo(lambda) ->", type(fn).__name__, fn(1))
assert isinstance(arr, tvm_ffi.Array) and isinstance(mp, tvm_ffi.Map) and isinstance(fn, tvm_ffi.Function)
assert fn(41) == 42
# Small strings travel inline (kTVMFFISmallStr); long ones as heap Str objects; both come back as Python str
assert echo("short") == "short" and echo("a much longer string") == "a much longer string"

# --- 3. Type table: keys, indices, child-slot ranges ----------------------------------------------------
idx = {k: core._object_type_key_to_index(k) for k in
       ("ffi.Object", "ffi.Array", "ffi.Map", "ffi.Function", "ir.Expr", "ir.Var", "ir.GlobalVar", "ir.Call",
        "ir.Type", "ir.PrimType", "ir.IRModule", "sym.Analyzer")}
print("6) type indices:", idx)
assert idx["ffi.Object"] == 64 and idx["ffi.Function"] == 68 and idx["ffi.Array"] == 71  # static (c_api.h)
assert all(idx[k] >= 128 for k in ("ir.Expr", "ir.Var", "ir.IRModule", "sym.Analyzer"))  # dynamic (>= 128)
# ir.Expr reserves 64 child slots, so its subclasses' indices fall right after it (O(1) IsInstance check)
assert idx["ir.Expr"] < idx["ir.Var"] <= idx["ir.Expr"] + 64
assert idx["ir.Expr"] < idx["ir.Call"] <= idx["ir.Expr"] + 64
assert idx["ir.Type"] < idx["ir.PrimType"] <= idx["ir.Type"] + 14
assert core._object_type_key_to_index("no.such.Type") is None
x = tvm.ir.Var("x", tvm.ir.PrimType("int32"))
print("   tvm.ir.Var('x', int32):", type(x).__name__, "type key", x.__tvm_ffi_type_info__.type_key,
      "| MRO has tvm_ffi.core.Object:", tvm_ffi.Object in type(x).__mro__)

# register_object needs an existing C++ type key
try:
    tvm_ffi.register_object("demo.NotDefinedInCxx")(type("Fake", (tvm_ffi.Object,), {}))
    raise AssertionError("expected failure")
except ValueError as err:
    print("7) register_object unknown key ->", err)


# --- 4. Python-defined ffi classes and structural equality ----------------------------------------------
@py_class("demo.Pair")
class Pair(tvm_ffi.Object):
    a: int
    b: str


p1, p2, p3 = Pair(1, "x"), Pair(1, "x"), Pair(2, "x")
print("8) py_class demo.Pair index", core._object_type_key_to_index("demo.Pair"),
      "| p1 == p2 (identity):", p1 == p2,
      "| structural_equal(p1,p2):", tvm_ffi.structural_equal(p1, p2),
      "| structural_equal(p1,p3):", tvm_ffi.structural_equal(p1, p3))
assert not (p1 == p2)  # default Python __eq__ is pointer identity
assert tvm_ffi.structural_equal(p1, p2) and not tvm_ffi.structural_equal(p1, p3)
assert tvm_ffi.structural_hash(p1) == tvm_ffi.structural_hash(p2)
assert tvm_ffi.structural_equal([p1, {"k": p2}], [p2, {"k": p1}])  # containers compare recursively
# A Python-defined object passes through C++ and comes back as the same Python class
assert type(echo(p1)) is Pair and echo(p1).b == "x"

# --- 5. Errors crossing the boundary ---------------------------------------------------------------------
raise_err = tvm_ffi.get_global_func("testing.test_raise_error")
try:
    raise_err("ValueError", "raised in C++")
except ValueError as err:
    print("9) C++ -> Python error type:", type(err).__name__, "| message:", str(err).splitlines()[0])


def py_fail(v):
    raise KeyError(f"python callback failed on {v}")


try:
    apply(py_fail, 5)  # Python -> C++ -> Python (raises) -> C++ (propagates via TLS error) -> Python
except KeyError as err:
    print("10) Python callback error through C++ comes back as:", type(err).__name__, err)
print("OK")
