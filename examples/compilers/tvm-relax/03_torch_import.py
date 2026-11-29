# env: tvm
# expect-contains: OK
# Import a PyTorch model into Relax with torch.export + from_exported_program, keep the batch dimension dynamic
# (torch.export.Dim -> a symbolic Relax var with tir_var_upper_bound), compile once, compare with PyTorch at two
# batch sizes; then override an ATen op with custom_convert_map (how you handle an unsupported op).
import numpy as np
import torch
import tvm
from torch.export import Dim, export
from tvm import relax
from tvm.relax.frontend.torch import from_exported_program

torch.manual_seed(0)


class Net(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.conv = torch.nn.Conv2d(3, 8, 3, padding=1)
        self.bn = torch.nn.BatchNorm2d(8)
        self.fc = torch.nn.Linear(8, 10)

    def forward(self, x):
        y = torch.relu(self.bn(self.conv(x)))
        y = y.mean(dim=(2, 3))
        return torch.nn.functional.softmax(self.fc(y), dim=-1)


model = Net().eval()
example = (torch.randn(2, 3, 16, 16),)
batch = Dim("batch", min=1, max=64)
ep = export(model, example, dynamic_shapes={"x": {0: batch}})

mod = from_exported_program(ep, keep_params_as_input=False, unwrap_unit_return_tuple=True)
main = mod["main"]
print("imported signature:", [str(p.ty) for p in main.params], "->", main.ret_ty)
print("function attrs:", {k: str(v) for k, v in main.attrs.items()})
# The symbolic var is named after torch's internal symbol (e.g. "s77"), NOT after Dim("batch")
sym = str(main.params[0].ty.shape[0])
assert sym != "batch" and int(main.attrs["tir_var_upper_bound"][sym]) == 64  # from Dim(max=64)
assert int(main.attrs["tir_var_lower_bound"][sym]) == 1
ops = sorted({str(b.value.op.name) for blk in main.body.blocks for b in blk.bindings
              if isinstance(b.value, relax.Call) and isinstance(b.value.op, tvm.ir.Op)})
print("Relax ops after import:", ops)

target = tvm.target.Target("llvm")
ex = tvm.compile(mod, target, relax_pipeline=relax.get_default_pipeline(target))
vm = relax.VirtualMachine(ex, tvm.cpu())
for n in (1, 5):
    x = torch.randn(n, 3, 16, 16)
    with torch.no_grad():
        ref = model(x).numpy()
    got = vm["main"](tvm.runtime.tensor(x.numpy())).numpy()
    np.testing.assert_allclose(got, ref, rtol=1e-4, atol=1e-5)
    print(f"batch {n}: max |tvm - torch| = {np.abs(got - ref).max():.2e}")

# custom_convert_map: key = ATen overload name without "aten." (as in the converter table), value = fn(node, importer)
# returning a relax expression emitted through importer.block_builder. Here: replace relu by leaky clamp-at-zero
# built from maximum, just to show the hook. The same mechanism handles ops that the importer rejects with
# "Unsupported function types [...]".
calls = []


def my_relu(node, importer):
    calls.append(node.name)
    x = importer.env[node.args[0]]
    return importer.block_builder.emit(relax.op.maximum(x, relax.const(0.0, "float32")))


mod2 = from_exported_program(ep, custom_convert_map={"relu.default": my_relu}, unwrap_unit_return_tuple=True)
assert calls, "custom converter was not used"
print("custom converter called for nodes:", calls)
ex2 = tvm.compile(mod2, target)
x = torch.randn(3, 3, 16, 16)
np.testing.assert_allclose(relax.VirtualMachine(ex2, tvm.cpu())["main"](tvm.runtime.tensor(x.numpy())).numpy(),
                           model(x).detach().numpy(), rtol=1e-4, atol=1e-5)
print("custom-converted model matches torch")


# An op without a converter fails up front, listing every missing ATen op
class Odd(torch.nn.Module):
    def forward(self, x):
        return torch.special.i0e(x)


try:
    from_exported_program(export(Odd(), (torch.randn(4),)))
    print("i0e imported (converter exists)")
except AssertionError as e:
    print("unsupported op ->", e)
print("OK")
