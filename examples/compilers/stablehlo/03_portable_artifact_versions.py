# env: openxla
# expect-contains: OK
# Shows: StableHLO compatibility in practice: version queries, serializing a module to a portable artifact
# (StableHLO -> VHLO -> target version -> MLIR bytecode with producer "StableHLO_vX.Y.Z"), deserializing it back,
# what happens when the target is too old for an op (fma needs 1.24.0; exp2 needs 1.23.0 but has an opt-in
# expander), what the VHLO form looks like, foreign dialects, and what jax.export writes.
import os
import sys
import tempfile

import jax
import jax.numpy as jnp
from jaxlib.mlir import ir, passmanager
from jaxlib.mlir._mlir_libs import _jax_mlir_ext
from jaxlib.mlir.dialects import chlo, stablehlo


def make_ctx():
    ctx = ir.Context()
    registry = ir.DialectRegistry()
    _jax_mlir_ext.register_dialects(registry)   # func, arith, shape, tensor, vhlo, ... (as JAX does)
    ctx.append_dialect_registry(registry)
    ctx.load_all_available_dialects()
    stablehlo.register_dialect(ctx)
    chlo.register_dialect(ctx)
    return ctx


def header(artifact: bytes) -> str:
    # MLIR bytecode = magic b"ML\xefR", bytecode format version as a prefix varint (one byte: (v << 1) | 1),
    # then the producer string (NUL-terminated)
    end = artifact.index(b"\0")
    version = artifact[4] >> 1 if artifact[4] & 1 else None
    return f"{artifact[:end + 1]!r} (bytecode format v{version})"


cur, mn = stablehlo.get_current_version(), stablehlo.get_minimum_version()
reqs = {r.name: stablehlo.get_version_from_compatibility_requirement(r)
        for r in stablehlo.StablehloCompatibilityRequirement}
print("current", cur, "minimum", mn, "api", stablehlo.get_api_version(), "requirements", reqs)
assert cur == "1.27.4" and mn == "0.9.0" and reqs["WEEK_4"] == "1.25.1" and reqs["WEEK_12"] == "1.20.0"

BASIC = """
func.func @main(%a: tensor<4xf32>, %b: tensor<4xf32>) -> tensor<4xf32> {
  %0 = stablehlo.add %a, %b : tensor<4xf32>
  %1 = stablehlo.exponential %0 : tensor<4xf32>
  return %1 : tensor<4xf32>
}"""
FMA = """
func.func @main(%a: tensor<4xf32>, %b: tensor<4xf32>, %c: tensor<4xf32>) -> tensor<4xf32> {
  %0 = stablehlo.fma %a, %b, %c : tensor<4xf32>
  return %0 : tensor<4xf32>
}"""
EXP2 = """
func.func @main(%a: tensor<4xf32>) -> tensor<4xf32> {
  %0 = stablehlo.exp2 %a : tensor<4xf32>
  return %0 : tensor<4xf32>
}"""

# 1) serialize the same program for several targets; the producer string records the target
for target in [cur, "1.19.0", "0.9.0"]:
    with make_ctx():
        m = ir.Module.parse(BASIC)
        art = stablehlo.serialize_portable_artifact(m, target)
    print(f"target {target:7s}: {len(art):4d} bytes, header {header(art)}")
    assert art.startswith(b"ML\xefR") and f"StableHLO_v{target}".encode() in art

# 2) round trip: deserialize (VHLO(any version in window) -> VHLO(current) -> StableHLO)
with make_ctx() as ctx:
    art = stablehlo.serialize_portable_artifact(ir.Module.parse(BASIC), "0.9.0")
    back = stablehlo.deserialize_portable_artifact(ctx, art)
    print("deserialized from a 0.9.0 artifact:\n", back)
    assert "stablehlo.exponential" in str(back)

# 3) what VHLO looks like (the versioned dialect inside the artifact)
with make_ctx():
    m = ir.Module.parse(BASIC)
    passmanager.PassManager.parse("builtin.module(stablehlo-legalize-to-vhlo)").run(m.operation) \
        if (stablehlo.register_stablehlo_passes() or True) else None
    vhlo_text = str(m)
    print("VHLO (current):", [l.strip()[:100] for l in vhlo_text.splitlines() if "vhlo.exponential" in l][0])
    passmanager.PassManager.parse("builtin.module(vhlo-to-version{target=1.0.0})").run(m.operation)
    print("VHLO (1.0.0):  ", [l.strip()[:100] for l in str(m).splitlines() if "vhlo.exponential" in l][0])
    assert "vhlo.exponential_v1" in str(m)

# 4) too-old target: fma exists since 1.24.0 and has no expander
for target in ["1.24.0", "1.19.0"]:
    with make_ctx():
        try:
            art = stablehlo.serialize_portable_artifact(ir.Module.parse(FMA), target)
            print(f"fma -> {target}: OK {header(art)}")
        except ValueError as e:
            print(f"fma -> {target}: ValueError: {e}")
            assert target == "1.19.0"

# The MLIR diagnostic behind that ValueError is printed to stderr by default; capture it with a handler:
with make_ctx() as ctx:
    diags = []
    ctx.attach_diagnostic_handler(lambda d: diags.append(str(d)) or True)
    try:
        stablehlo.serialize_portable_artifact(ir.Module.parse(FMA), "1.19.0")
    except ValueError:
        pass
    print("diagnostics:", diags)
    assert any("failed to convert VHLO to v1.19.0" in d for d in diags)

# 5) exp2 (1.23.0) also fails for 1.22.0 (JAX's WEEK_4 target up to jaxlib 0.12.1) unless the compatibility expander
#    runs first
with make_ctx() as ctx:
    ctx.attach_diagnostic_handler(lambda d: True)  # silence
    try:
        stablehlo.serialize_portable_artifact(ir.Module.parse(EXP2), "1.22.0")
        raise SystemExit("expected failure")
    except ValueError as e:
        print("exp2 -> 1.22.0 without expander:", e)
    m = ir.Module.parse(EXP2)
    passmanager.PassManager.parse("builtin.module(stablehlo-compatibility-expander{target=1.22.0})").run(m.operation)
    print("after stablehlo-compatibility-expander{target=1.22.0}:\n", m)
    art = stablehlo.serialize_portable_artifact(m, "1.22.0")
    print("exp2 -> 1.22.0 after expander: OK", header(art))

# 6) ops of other dialects are rejected unless allow_other_dialects=True
MIXED = """
func.func @main(%a: tensor<4xf32>) -> tensor<4xf32> {
  %0 = chlo.erf %a : tensor<4xf32> -> tensor<4xf32>
  return %0 : tensor<4xf32>
}"""
with make_ctx() as ctx:
    diags = []
    ctx.attach_diagnostic_handler(lambda d: diags.append(str(d)) or True)
    try:
        stablehlo.serialize_portable_artifact(ir.Module.parse(MIXED), cur)
        print("chlo serialized?!")
    except ValueError as e:
        print("chlo.erf in module:", e, "| diagnostics:", diags[:2])
    m = ir.Module.parse(MIXED)
    passmanager.PassManager.parse("builtin.module(func.func(chlo-legalize-to-stablehlo))").run(m.operation)
    art = stablehlo.serialize_portable_artifact(m, cur)
    print("after chlo-legalize-to-stablehlo:", len(art), "bytes OK")

# 7) what jax.export writes: a portable artifact at the WEEK_4 target
exp = jax.export.export(jax.jit(lambda x: jnp.exp2(x) * 2.0))(jax.ShapeDtypeStruct((4,), jnp.float32))
print("jax.export calling_convention_version:", exp.calling_convention_version,
      "| artifact header:", header(exp.mlir_module_serialized))
assert b"StableHLO_v1.25.1" in exp.mlir_module_serialized
txt = exp.mlir_module()
# 1.25.1 has exp2, but JAX's own lowering still expands it for export (its 3-week forward-compatibility mode,
# lax._exp2_lower); jax_export_ignore_forward_compatibility keeps the op
print("exp2 expanded by JAX's export lowering?", "stablehlo.exp2" not in txt,
      [l.strip()[:90] for l in txt.splitlines() if "exponential" in l or "exp2" in l])
assert "stablehlo.exp2" not in txt
jax.config.update("jax_export_ignore_forward_compatibility", True)
txt2 = jax.export.export(jax.jit(lambda x: jnp.exp2(x) * 2.0))(jax.ShapeDtypeStruct((4,), jnp.float32)).mlir_module()
jax.config.update("jax_export_ignore_forward_compatibility", False)
print("with export_ignore_forward_compatibility: stablehlo.exp2 kept?", "stablehlo.exp2" in txt2)
assert "stablehlo.exp2" in txt2
ser = exp.serialize()
print("Exported.serialize():", len(ser), "bytes (flatbuffer wrapper); roundtrip:",
      jax.export.deserialize(ser).in_avals)
print("OK")
