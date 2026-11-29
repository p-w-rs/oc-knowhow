# env: openxla
# expect-contains: OK
# Shows: parsing StableHLO text with jaxlib's MLIR Python bindings (no JAX tracing), walking ops and regions,
# reading typed attributes (DotDimensionNumbers, ComparisonDirectionAttr), the generic vs pretty form, verifying,
# and what a verifier error and a parse error look like. Also builds a tiny function with the Python op builders.
from jaxlib.mlir import ir
from jaxlib.mlir._mlir_libs import _jax_mlir_ext
from jaxlib.mlir.dialects import chlo, func, stablehlo

SRC = """
func.func @main(%x: tensor<4x8xf32>, %w: tensor<8x2xf32>) -> tensor<4xf32> {
  %0 = stablehlo.dot_general %x, %w, contracting_dims = [1] x [0] : (tensor<4x8xf32>, tensor<8x2xf32>) -> tensor<4x2xf32>
  %zero = stablehlo.constant dense<0.0> : tensor<f32>
  %1 = stablehlo.reduce(%0 init: %zero) across dimensions = [1] : (tensor<4x2xf32>, tensor<f32>) -> tensor<4xf32>
    reducer(%a: tensor<f32>, %b: tensor<f32>) {
      %s = stablehlo.add %a, %b : tensor<f32>
      stablehlo.return %s : tensor<f32>
    }
  %2 = stablehlo.compare GT, %1, %1, FLOAT : (tensor<4xf32>, tensor<4xf32>) -> tensor<4xi1>
  %3 = stablehlo.select %2, %1, %1 : tensor<4xi1>, tensor<4xf32>
  return %3 : tensor<4xf32>
}
"""


def make_ctx():
    # Same recipe as jax._src.interpreters.mlir._create_ir_context, without importing jax:
    # the registry from _jax_mlir_ext brings func/arith/shape/tensor/vhlo/...; stablehlo and chlo register themselves.
    ctx = ir.Context()
    registry = ir.DialectRegistry()
    _jax_mlir_ext.register_dialects(registry)
    ctx.append_dialect_registry(registry)
    ctx.load_all_available_dialects()
    stablehlo.register_dialect(ctx)
    chlo.register_dialect(ctx)
    return ctx


ctx = make_ctx()
with ctx:
    module = ir.Module.parse(SRC)
    module.operation.verify()
    print("parsed + verified OK")

    def walk(op, depth=0):
        name = op.name
        print("  " * depth + name, [str(r.type) for r in op.results])
        if name == "stablehlo.dot_general":
            dn = stablehlo.DotDimensionNumbers(op.attributes["dot_dimension_numbers"])
            print("  " * depth + "  dims: lhs_contracting", dn.lhs_contracting_dimensions,
                  "rhs_contracting", dn.rhs_contracting_dimensions,
                  "batching", dn.lhs_batching_dimensions)
            assert dn.lhs_contracting_dimensions == [1] and dn.rhs_contracting_dimensions == [0]
        if name == "stablehlo.compare":
            cd = stablehlo.ComparisonDirectionAttr(op.attributes["comparison_direction"])
            print("  " * depth + "  direction:", cd.value)
            assert cd.value == "GT"
        for region in op.regions:
            for block in region.blocks:
                for inner in block.operations:
                    walk(inner.operation, depth + 1)

    walk(module.operation)

    # Generic form shows every op as "dialect.op"(operands) <{properties}> ({regions}) : type
    generic = module.operation.get_asm(print_generic_op_form=True)
    line = [l for l in generic.splitlines() if "stablehlo.reduce" in l][0]
    print("generic form of reduce:", line.strip()[:110])
    assert '"stablehlo.reduce"' in line

    # Build a function with the Python op builders (InsertionPoint + location required)
    loc = ir.Location.unknown()
    with loc:
        m2 = ir.Module.create()
        f32 = ir.F32Type.get()
        t = ir.RankedTensorType.get([3], f32)
        with ir.InsertionPoint(m2.body):
            fn = func.FuncOp("main", ir.FunctionType.get([t, t], [t]))
            entry = fn.add_entry_block()
            with ir.InsertionPoint(entry):
                s = stablehlo.add(entry.arguments[0], entry.arguments[1])
                p = stablehlo.multiply(s, s)
                func.ReturnOp([p])
        m2.operation.verify()
        print("built with builders:\n", m2)
        assert "stablehlo.multiply" in str(m2)

# Verifier failure: declared result type disagrees with the shape the op implies
BAD = """
func.func @main(%a: tensor<4xf32>, %b: tensor<4xf32>) -> tensor<5xf32> {
  %0 = "stablehlo.add"(%a, %b) : (tensor<4xf32>, tensor<4xf32>) -> tensor<5xf32>
  return %0 : tensor<5xf32>
}
"""
ctx2 = make_ctx()
try:
    with ctx2:
        ir.Module.parse(BAD)   # parse also runs the verifier
    raise SystemExit("expected a verifier error")
except ir.MLIRError as e:
    msg = str(e)
    print("verifier error:", " ".join(msg.split())[:300])
    assert "stablehlo.add" in msg

# Parse failure: unknown op in a registered dialect
try:
    with make_ctx():
        ir.Module.parse("func.func @f(%a: tensor<f32>) -> tensor<f32> { %0 = stablehlo.frobnicate %a : tensor<f32>\n return %0 : tensor<f32> }")
    raise SystemExit("expected a parse error")
except ir.MLIRError as e:
    print("parse error:", " ".join(str(e).split())[:200])
print("OK")
