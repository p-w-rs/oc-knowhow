# env: tvm
# expect-contains: OK
# Shows the TVM 0.27 pass infrastructure: writing a module pass and a PrimFunc pass in Python, Sequential with
# opt_level gating, disabled_pass and required_pass, the fact that calling a pass directly bypasses the gating,
# pass instruments (custom hooks incl. should_run, PassTimingInstrument, DumpIR), config validation and
# list_configs, the testing.immutable_module check, and a pass error that is rendered with the TVMScript location.
from __future__ import annotations

import tempfile
from pathlib import Path

import tvm
import tvm_ffi
from tvm.ir.instrument import DumpIR, PassTimingInstrument, pass_instrument
from tvm.script import tirx as T


@T.prim_func(s_tir=True)
def scale(A: T.Buffer((8,), "float32"), B: T.Buffer((8,), "float32")):
    for i in range(8):
        with T.sblock("B"):
            vi = T.axis.spatial(8, i)
            B[vi] = A[vi] * T.float32(2.0)


mod = tvm.IRModule({"scale": scale})


# --- 1. Two custom passes ---------------------------------------------------------------------------------------
@tvm.ir.transform.module_pass(opt_level=1, name="AddModuleAttr")
def add_module_attr(m: tvm.IRModule, ctx: tvm.transform.PassContext) -> tvm.IRModule:
    # Module pass: sees the whole IRModule, may add/remove functions. Return a new module (don't mutate input).
    return m.with_attr("demo.touched", True)


@tvm.tirx.transform.prim_func_pass(opt_level=3, name="TagPrimFuncs")
def tag_prim_funcs(func: tvm.tirx.PrimFunc, m: tvm.IRModule, ctx) -> tvm.tirx.PrimFunc:
    # PrimFunc pass: called once per PrimFunc in the module.
    return func.with_attr("demo.tag", ctx.opt_level)


print("1) pass objects:", type(add_module_attr).__name__, add_module_attr.info,
      "|", type(tag_prim_funcs).__name__, tag_prim_funcs.info)


# --- 2. A recording instrument --------------------------------------------------------------------------------
@pass_instrument
class Recorder:
    def __init__(self, skip: str | None = None):
        self.events: list[str] = []
        self.skip = skip

    def enter_pass_ctx(self):
        self.events.append("enter_ctx")

    def exit_pass_ctx(self):
        self.events.append("exit_ctx")

    def should_run(self, m, info):
        return info.name != self.skip

    def run_before_pass(self, m, info):
        self.events.append(f"before:{info.name}")

    def run_after_pass(self, m, info):
        self.events.append(f"after:{info.name}")


seq = tvm.transform.Sequential([add_module_attr, tag_prim_funcs], name="Demo")

# opt_level=2: TagPrimFuncs (opt_level 3) is gated off by Sequential
rec = Recorder()
with tvm.transform.PassContext(opt_level=2, instruments=[rec]):
    out = seq(mod)
print("2) opt_level=2 events:", rec.events)
assert out.attrs["demo.touched"] and "demo.tag" not in out["scale"].attrs
assert rec.events == ["enter_ctx", "before:Demo", "before:AddModuleAttr", "after:AddModuleAttr", "after:Demo",
                      "exit_ctx"]

# opt_level=3: both run; the PrimFunc pass sees ctx.opt_level
with tvm.transform.PassContext(opt_level=3):
    out3 = seq(mod)
print("3) opt_level=3: demo.tag =", out3["scale"].attrs["demo.tag"])
assert int(out3["scale"].attrs["demo.tag"]) == 3

# disabled_pass beats opt_level; required_pass beats opt_level
with tvm.transform.PassContext(opt_level=3, disabled_pass=["TagPrimFuncs"]):
    out_dis = seq(mod)
with tvm.transform.PassContext(opt_level=0, required_pass=["AddModuleAttr", "TagPrimFuncs"]):
    out_req = seq(mod)
print("4) disabled_pass -> tag present:", "demo.tag" in out_dis["scale"].attrs,
      "| required_pass at opt_level=0 -> touched:", bool(out_req.attrs["demo.touched"]),
      "tag:", int(out_req["scale"].attrs["demo.tag"]))
assert "demo.tag" not in out_dis["scale"].attrs and int(out_req["scale"].attrs["demo.tag"]) == 0

# Calling a pass object directly bypasses opt_level/disabled gating (only Sequential checks PassEnabled)
with tvm.transform.PassContext(opt_level=0, disabled_pass=["TagPrimFuncs"]):
    direct = tag_prim_funcs(mod)
print("5) direct call under opt_level=0 + disabled -> tag:", int(direct["scale"].attrs["demo.tag"]))
assert "demo.tag" in direct["scale"].attrs

# An instrument's should_run=False skips a pass (returns the input module unchanged)
rec2 = Recorder(skip="AddModuleAttr")
with tvm.transform.PassContext(opt_level=3, instruments=[rec2]):
    out_skip = seq(mod)
print("6) should_run skip -> events:", [e for e in rec2.events if "AddModuleAttr" in e or "Tag" in e],
      "| touched attr present:", out_skip.attrs is not None and "demo.touched" in out_skip.attrs)
assert "before:AddModuleAttr" not in rec2.events

# --- 3. Built-in instruments: timing and IR dumps --------------------------------------------------------------
timing = PassTimingInstrument()
with tempfile.TemporaryDirectory() as tmp:
    dump_dir = Path(tmp) / "ir_dump"
    pipeline = tvm.transform.Sequential(
        [add_module_attr, tvm.tirx.transform.StmtSimplify(), tvm.tirx.transform.RemoveNoOp()], name="Pipe")
    with tvm.transform.PassContext(opt_level=3, instruments=[timing, DumpIR(dump_dir)]):
        pipeline(mod)
        profile = timing.render()  # must be called while the context (and instrument) is active
    files = sorted(p.name for p in dump_dir.iterdir())
    first = (dump_dir / files[0]).read_text().splitlines()
print("7) PassTimingInstrument.render():\n" + "\n".join("   " + ln for ln in profile.strip().splitlines()))
print("8) DumpIR files:", files, "| first lines of", files[0] + ":", first[:2])
assert files == ["000_AddModuleAttr.py", "001_tirx.StmtSimplify.py", "002_tirx.RemoveNoOp.py", "003_Pipe.py"]

# --- 4. Config options are validated against the C++ registry ---------------------------------------------------
cfgs = tvm.transform.PassContext.list_configs()
print("9)", len(cfgs), "registered config options, e.g. tirx.disable_vectorize ->",
      cfgs["tirx.disable_vectorize"]["type"])
try:
    tvm.transform.PassContext(config={"tir.disable_vectorize": True})  # pre-0.27 spelling
    raise AssertionError("expected rejection")
except AttributeError as err:
    print("10) PassContext(config={'tir.disable_vectorize': True}) ->", type(err).__name__ + ":",
          str(err)[:60] + " ...")


# --- 5. testing.immutable_module catches passes that mutate their input in place --------------------------------
@tvm.ir.transform.module_pass(opt_level=0, name="GoodPass")
def good_pass(m, ctx):
    return m.with_attr("demo.good", 1)


with tvm.transform.PassContext(config={"testing.immutable_module": True}):
    good = good_pass(mod)
assert "demo.good" in good.attrs and (mod.attrs is None or "demo.good" not in mod.attrs)
print("11) testing.immutable_module=True: a functional pass passes the before/after structural-hash check")


# --- 6. Errors raised inside a pass carry the pass name ------------------------------------------------------------
@tvm.ir.transform.module_pass(opt_level=0, name="Exploding")
def exploding(m, ctx):
    raise ValueError("bad IR found by my pass")


try:
    exploding(mod)
except ValueError as err:
    print("12) error from a Python module pass ->", type(err).__name__ + ":", str(err).splitlines()[0])
print("OK")
