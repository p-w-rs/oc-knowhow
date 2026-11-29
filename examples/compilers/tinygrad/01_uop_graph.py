# env: tinygrad
# expect-contains: OK
# Shows: a Tensor is a lazy UOp graph (hash-consed, shapes from movement UOps, no ShapeTracker), and what
# Tensor.realize() does at tinygrad master 20b7190: export (storage + EXTERNs) -> schedule (create_linear: kernel ASTs)
# -> compile -> run. Also the pitfall that export/schedule_linear rebind the Tensor to storage that is not filled yet.
import numpy as np
from tinygrad import Tensor, Device, UOp, dtypes
from tinygrad.uop.ops import Ops, GroupOp
from tinygrad.codegen import create_linear

print("default device:", Device.DEFAULT)

# 1. laziness: building the expression creates UOps only, no kernel runs
a = Tensor([1.0, 2.0, 3.0, 4.0])            # data lands on the PYTHON device, then COPY to the default device
b = Tensor.ones(4).contiguous()              # contiguous() = a STAGE: "materialize this"
c = (a * 2 + b).sum()                        # sum = REDUCE over the leading axis
ops = sorted({u.op.name for u in c.uop.toposort()})
print("ops in c's graph:", ops)
assert "REDUCE" in ops and "COPY" in ops and "STAGE" in ops and not c.uop.is_realized
print(c.uop.render_uir())                    # UIR: one line per UOp (uop/uir.py); repr(c.uop) is the nested form

# 2. hash-consing: structurally equal UOps are the same Python object (UOpMetaClass.ucache, uop/ops.py:193)
x = Tensor.empty(2, 3)
assert (x.uop + 1.0) is (x.uop + 1.0)
print("hash-consed: (x.uop+1.0) is (x.uop+1.0) ->", (x.uop + 1.0) is (x.uop + 1.0))

# 3. shapes are derived from movement UOps (RESHAPE/EXPAND/PERMUTE/PAD/SHRINK); their args are src UOps (.marg)
v = x.permute(1, 0).reshape(6).pad(((1, 1),)).uop
print("movement chain:", [u.op.name for u in v.toposort() if u.op in GroupOp.Movement], "shape", v.shape, "pad marg", v.marg)
assert v.shape == (8,) and v.base is x.uop.base

# 4. what realize() does, step by step (tensor.py:270): export -> compile -> run
fn, externs = Tensor.export(c)               # c now points at fresh storage; fn has EXTERN slots, no runtime state
print("after export, c.uop:", c.uop.op.name, "of", c.uop.base.op.name, "| externs:", [(e.op.name, e.device) for e in externs])
sched = create_linear(fn)                    # the scheduler: LINEAR of CALLs (kernel ASTs, copies), device independent
for i, call in enumerate(sched.src):
  kind = call.body.op.name if call.body.op is not Ops.SINK else f"kernel {call.body.arg.name}"
  print(f"  schedule[{i}]: {kind:12s} args={[s.op.name for s in call.src[1:]]}")
fused = sched.src[-1].body
print("fused kernel AST (rangeified: RANGE/INDEX/REDUCE/STORE/END):")
print(fused.render_uir())
assert sum(call.body.op is Ops.SINK for call in sched.src) == 2   # ones-fill kernel + fused mul/add/reduce kernel
linear = Tensor.compile(fn)                  # codegen + device compile (back half); on METAL calls become HCQ batches
print("compiled LINEAR:", len(linear.src), "entries:", [e.without_after.body.op.name for e in linear.src])
Tensor.run(linear, externs)
print("c =", c.item())
assert c.item() == 24.0

# 5. the plain path does all of that in one call
d = (Tensor([1.0, 2.0, 3.0, 4.0]) * 2 + 1).sum().realize()
assert d.uop.base.op is Ops.BUFFER and d.uop.is_realized and d.item() == 24.0
print("after realize, d.uop:", d.uop.render_uir().replace("\n", " ; "))

# 6. PITFALL: schedule_linear()/export() give the tensor storage but do not run anything. realize() is then a no-op
e = (Tensor([1.0, 2.0, 3.0, 4.0]) * 2 + 1).sum()
_ = e.schedule_linear()
assert not e.uop.base.needs_storage()        # so realize() skips it and e.item() would read unwritten memory
print("after schedule_linear, needs_storage:", e.uop.base.needs_storage(), "-> run it via Tensor.run(Tensor.compile(fn), externs)")

# 7. numpy input lives on the NPY device and is copied lazily; results compare exactly here
n = np.arange(6, dtype=np.float32).reshape(2, 3)
t = Tensor(n)
assert t.uop.op is Ops.COPY and t.uop.src[0].base.device == "NPY"
np.testing.assert_allclose((t.T @ t).numpy(), n.T @ n)
print("numpy round trip OK; Tensor(n).uop:", t.uop.op.name, "from", t.uop.src[0].base.device)
print("OK")
