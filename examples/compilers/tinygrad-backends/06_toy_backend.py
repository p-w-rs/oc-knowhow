# env: tinygrad
# needs: clang
# Shows: the minimum to add a backend at this commit, as a toy "TOY" device that runs on the host CPU:
#   Renderer (here: ClangRenderer subclass emitting a normal C ABI) + Compiler (clang -shared -> .dylib/.so bytes)
#   + Program (load the bytes, call with buffer pointers) + Compiled device (HostAllocator) registered as tinygrad.runtime.ops_toy.
# Then a deliberately broken renderer (renders ADD as SUB) is caught by VALIDATE_WITH_CPU=1, which reruns each kernel on CPU
# and compares outputs (np.testing.assert_allclose, rtol=atol=1e-3).
import sys, types, ctypes, subprocess, tempfile, pathlib
import numpy as np
from tinygrad import Tensor, Device, dtypes
from tinygrad.helpers import Context, Target
from tinygrad.device import Compiled, HostAllocator, Program
from tinygrad.renderer import Compiler, TinyELF
from tinygrad.renderer.cstyle import ClangRenderer
from tinygrad.uop.ops import Ops

class ToyCompiler(Compiler):
  def __init__(self): super().__init__("compile_toy")            # cachekey: compiled bytes go to the sqlite disk cache (CCACHE=1)
  def compile(self, src:str) -> bytes:
    with tempfile.TemporaryDirectory() as d:
      p = pathlib.Path(d)
      (p/"k.c").write_text(src)
      subprocess.check_call(["clang", "-shared", "-O2", "-fPIC", "-o", str(p/"k.so"), str(p/"k.c")])
      return (p/"k.so").read_bytes()

class ToyRenderer(ClangRenderer):
  packed_args = False                       # ClangRenderer packs args into one byte buffer; a toy runtime wants f(float*, float*, ...)
  def __init__(self, target:Target):
    super().__init__(target)
    self.compiler = ToyCompiler()

class BuggyToyRenderer(ToyRenderer):        # a renderer bug: ADD is emitted as '-'
  code_for_op = {**ToyRenderer.code_for_op, Ops.ADD: lambda a, b, dtype: f"({a}-{b})"}

class ToyProgram(Program):
  def __init__(self, dev, obj:TinyELF, links):
    self.tmp = tempfile.NamedTemporaryFile(suffix=".so")
    self.tmp.write(obj.lib); self.tmp.flush()
    self.fxn = ctypes.CDLL(self.tmp.name)[obj.name]          # obj.name is the kernel's function name
  def __call__(self, *args, global_size=(1,1,1), local_size=(1,1,1), wait=False, timeout=None, **kw):
    # buffers arrive as raw addresses (HostAllocator storage), scalars (Variables) as ints. CPU-style renderers keep all
    # ranges as loops (has_local=False, global_max=(1,0,0)), so global/local sizes stay (1,1,1).
    self.fxn(*[ctypes.c_void_p(a) for a in args])
    return None

class ToyDevice(Compiled):
  renderers = [ToyRenderer, BuggyToyRenderer]                 # DEV=TOY -> first one that constructs; DEV=TOY:BUGGYTOY picks the 2nd
  def __init__(self, device:str):
    super().__init__(device, HostAllocator(self), ToyProgram, arch="arm64,native" if sys.platform == "darwin" else "x86_64,native")

# Device[...] imports tinygrad.runtime.ops_<name> and takes the class named <Name>Device (device.py _Device.get_class)
mod = types.ModuleType("tinygrad.runtime.ops_toy")
mod.ToyDevice = ToyDevice
sys.modules["tinygrad.runtime.ops_toy"] = mod
Device._devices.append("TOY")

na, nb = np.arange(12, dtype=np.float32).reshape(3, 4), np.full((3, 4), 0.5, dtype=np.float32)
want = (na + nb).sum(axis=1) * 2
with Context(DEV="TOY"):
  out = ((Tensor(na) + Tensor(nb)).sum(axis=1) * 2).numpy()
print("TOY renderer:", type(Device["TOY"].renderer).__name__, "| result", out, "| expected", want)
assert np.allclose(out, want)
from tinygrad.codegen import to_program   # show the kernel source this backend compiles
ast = ((Tensor.empty(3, 4, device="TOY") + Tensor.empty(3, 4, device="TOY")).sum(axis=1) * 2).schedule_linear().src[-1].src[0]
print("\n".join("  | " + l for l in to_program(ast, Device["TOY"].renderer).src[2].arg.strip().split("\n")))

with Context(DEV="TOY:BUGGYTOY"):
  bad = ((Tensor(na) + Tensor(nb)).sum(axis=1) * 2).numpy()
print("\nBUGGYTOY renderer (no validation):", bad, "<- silently wrong")
assert not np.allclose(bad, want)
try:
  with Context(DEV="TOY:BUGGYTOY", VALIDATE_WITH_CPU=1):
    ((Tensor(na) + Tensor(nb)).sum(axis=1) * 2).numpy()
  raise RuntimeError("expected the validation to fail")
except AssertionError as e:
  print("VALIDATE_WITH_CPU=1 caught it:", str(e).strip().split("\n")[0], "|", [l for l in str(e).split("\n") if "Mismatched" in l][0].strip())
