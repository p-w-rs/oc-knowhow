# env: tinygrad
# expect-contains: OK
# Shows: tinygrad autograd. backward() runs compute_gradient (mixin/gradient.py), a reverse walk that applies the
# pm_gradient PatternMatcher (one rule per primitive Op) to build gradient UOp graphs lazily. Checked against numpy
# backprop on a 2-layer MLP; plus .gradient(), which tensors get .grad, detach, accumulation, and an SGD step (TRAINING=1).
import numpy as np
from tinygrad import Tensor, Context, nn
from tinygrad.uop.ops import Ops
from tinygrad.mixin.gradient import pm_gradient

rng = np.random.default_rng(0)
X, Y = rng.standard_normal((8, 4)).astype(np.float32), rng.integers(0, 3, 8)
W1, b1, W2 = (rng.standard_normal(s).astype(np.float32) * 0.5 for s in [(4, 16), (16,), (16, 3)])

# --- tinygrad: forward is lazy, backward builds gradient graphs, numpy() realizes them
x, w1, bias1, w2 = Tensor(X), Tensor(W1), Tensor(B1 := b1), Tensor(W2)
h = (x @ w1 + bias1).relu()
logits = h @ w2
loss = logits.sparse_categorical_crossentropy(Tensor(Y))
loss.backward()
print("loss:", loss.item())
print("w1.grad is a lazy UOp graph of", len(w1.grad.uop.toposort()), "UOps; realized:", w1.grad.uop.is_realized)

# --- numpy reference backprop
hp = X @ W1 + b1; hn = np.maximum(hp, 0); lg = hn @ W2
p = np.exp(lg - lg.max(1, keepdims=True)); p /= p.sum(1, keepdims=True)
ref_loss = -np.log(p[np.arange(8), Y]).mean()
dlg = p.copy(); dlg[np.arange(8), Y] -= 1; dlg /= 8
dW2 = hn.T @ dlg; dh = dlg @ W2.T; dh[hp <= 0] = 0
dW1, db1, dX = X.T @ dh, dh.sum(0), dh @ W1.T
np.testing.assert_allclose(loss.item(), ref_loss, rtol=1e-5)
for name, got, ref in [("w1", w1.grad, dW1), ("b1", bias1.grad, db1), ("w2", w2.grad, dW2), ("x", x.grad, dX)]:
  np.testing.assert_allclose(got.numpy(), ref, rtol=1e-4, atol=1e-6)
  print(f"d{name} matches numpy, max |diff| = {np.abs(got.numpy()-ref).max():.2e}")

# backward() fills .grad for EVERY live float tensor in the graph, intermediates included (tensor.py:514)
assert h.grad is not None and logits.grad is not None
print("intermediates got .grad too: h.grad", h.grad.shape, "logits.grad", logits.grad.shape)

# the rules: one gradient rule per primitive op; composite ops (relu, softmax, matmul) differentiate through their parts
print("pm_gradient has rules for:", sorted({o.name for p, _ in pm_gradient.patterns for o in (p.op or ())}))

# .gradient() returns gradients without touching .grad
a = Tensor([1.0, 2.0, 3.0])
(ga,) = (a * a).sum().gradient(a)
assert ga.tolist() == [2.0, 4.0, 6.0] and a.grad is None

# detach() stops the gradient; a second backward accumulates into .grad
b = Tensor([2.0]); (b.detach() * b).sum().backward(); assert b.grad.tolist() == [2.0]
c = Tensor([1.0, 2.0]); (c * 3).sum().backward(); (c * 3).sum().backward(); assert c.grad.tolist() == [6.0, 6.0]
# no gradient for ints, and a Python-scalar Tensor is a deviceless weak const: it silently gets no .grad
try: Tensor([1, 2]).sum().backward()
except RuntimeError as err: print("int backward -> RuntimeError:", err)
s = Tensor(3.0); (s * Tensor([1.0, 2.0])).sum().backward()
print("Tensor(3.0):", s.dtype, "device", s.device, "-> grad", s.grad)
assert s.grad is None

# optimizers refuse to step unless TRAINING=1; step() = realize(schedule_step()): params are updated with assign
opt = nn.optim.SGD([w1, bias1, w2], lr=0.1)
try: opt.step()
except RuntimeError as err: print("SGD.step() without TRAINING ->", str(err).splitlines()[0])
with Context(TRAINING=1): opt.step()
np.testing.assert_allclose(w2.numpy(), W2 - 0.1 * dW2, rtol=1e-4, atol=1e-6)
print("SGD step matches numpy; w2 is realized storage again:", w2.uop.base.op.name)
print("OK")
